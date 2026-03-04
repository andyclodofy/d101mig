"""
Migra los campos state_id, country_id y zip de res.partner desde Odoo v13 a Odoo v18.

Fases:
  1. Descarga catálogos de res.country y res.country.state de ambas versiones.
  2. Construye mapeos v13→v18 por nombre.
  3. Reporta estados/países en contactos v13 que NO pudieron mapearse a v18.
  3b. Opcionalmente, crea los estados faltantes en v18 (--create-states).
  4. Itera partners migrados (via migration.tracking) y actualiza los campos en v18.

Uso:
  python migrate_partner_location.py --dry-run --limit 20
  python migrate_partner_location.py --create-states --dry-run
  python migrate_partner_location.py

Autor: andyengit (adaptado por Antigravity)
"""

import argparse
import sys
from connections import odoo_v13, odoo_v18


# ── Fase 1 & 2: Construcción de mapeos ──────────────────────────────────────


def build_country_map():
    """
    Descarga todos los res.country de v13 y v18 y construye un dict
    {v13_country_id: v18_country_id} emparejando por nombre.

    Returns:
        tuple: (country_map, unmapped_countries)
            - country_map: dict {v13_id: v18_id}
            - unmapped_countries: list de dicts con países v13 sin correspondencia
    """
    print("\n📦 Descargando catálogo de países de v13...")
    v13_countries = odoo_v13.search_read(
        "res.country", [], fields=["id", "name", "code"]
    )
    print(f"   {len(v13_countries)} países en v13")

    print("📦 Descargando catálogo de países de v18...")
    v18_countries = odoo_v18.search_read(
        "res.country", [], fields=["id", "name", "code"]
    )
    print(f"   {len(v18_countries)} países en v18")

    # Indexar v18 por nombre
    v18_by_name = {}
    for c in v18_countries:
        v18_by_name[c["name"]] = c["id"]

    # También indexar por código ISO como fallback
    v18_by_code = {}
    for c in v18_countries:
        if c.get("code"):
            v18_by_code[c["code"]] = c["id"]

    country_map = {}  # {v13_id: v18_id}
    unmapped = []

    for c in v13_countries:
        v18_id = v18_by_name.get(c["name"])
        if not v18_id and c.get("code"):
            v18_id = v18_by_code.get(c["code"])
        if v18_id:
            country_map[c["id"]] = v18_id
        else:
            unmapped.append(c)

    print(f"   ✅ {len(country_map)} países mapeados, ⚠️ {len(unmapped)} sin mapeo")
    return country_map, unmapped


def build_state_map(country_map):
    """
    Descarga todos los res.country.state de v13 y v18 y construye un dict
    {v13_state_id: v18_state_id} emparejando por (nombre, country_id_v18).

    Args:
        country_map: dict {v13_country_id: v18_country_id}

    Returns:
        tuple: (state_map, unmapped_states)
            - state_map: dict {v13_id: v18_id}
            - unmapped_states: list de dicts con estados v13 sin correspondencia
    """
    print("\n📦 Descargando catálogo de estados/provincias de v13...")
    v13_states = odoo_v13.search_read(
        "res.country.state", [], fields=["id", "name", "code", "country_id"]
    )
    print(f"   {len(v13_states)} estados en v13")

    print("📦 Descargando catálogo de estados/provincias de v18...")
    v18_states = odoo_v18.search_read(
        "res.country.state", [], fields=["id", "name", "code", "country_id"]
    )
    print(f"   {len(v18_states)} estados en v18")

    # Indexar v18 por (name, country_id)
    v18_by_name_country = {}
    for s in v18_states:
        key = (s["name"], s["country_id"][0])
        v18_by_name_country[key] = s["id"]

    # También indexar por (code, country_id) como fallback
    v18_by_code_country = {}
    for s in v18_states:
        if s.get("code"):
            key = (s["code"], s["country_id"][0])
            v18_by_code_country[key] = s["id"]

    state_map = {}  # {v13_id: v18_id}
    unmapped = []

    for s in v13_states:
        v13_country_id = s["country_id"][0]
        v18_country_id = country_map.get(v13_country_id)

        if not v18_country_id:
            # Si el país no está mapeado, no podemos mapear el estado
            unmapped.append(s)
            continue

        # Intentar por nombre + país
        key_name = (s["name"], v18_country_id)
        v18_id = v18_by_name_country.get(key_name)

        # Fallback por código + país
        if not v18_id and s.get("code"):
            key_code = (s["code"], v18_country_id)
            v18_id = v18_by_code_country.get(key_code)

        if v18_id:
            state_map[s["id"]] = v18_id
        else:
            unmapped.append(s)

    print(f"   ✅ {len(state_map)} estados mapeados, ⚠️ {len(unmapped)} sin mapeo")
    return state_map, unmapped


# ── Fase 3: Reporte de estados/países en contactos sin mapeo ────────────────


def report_unmapped_in_contacts(country_map, state_map, batch_size=500):
    """
    Busca qué state_id y country_id están siendo usados en partners de v13
    y reporta los que NO tienen correspondencia en v18.

    Retorna True si todo está mapeado o el usuario decide continuar.
    """
    print("\n" + "=" * 70)
    print("🔍 VERIFICANDO ESTADOS/PAÍSES USADOS EN CONTACTOS v13")
    print("=" * 70)

    # Obtener partners que tienen state_id o country_id
    domain = ["|", ("state_id", "!=", False), ("country_id", "!=", False)]
    total = odoo_v13.search_count("res.partner", domain)
    print(f"Partners con ubicación en v13: {total}")

    # Recolectar IDs únicos usados
    used_country_ids = set()
    used_state_ids = set()
    offset = 0

    while offset < total:
        partners = odoo_v13.search_read(
            "res.partner",
            domain,
            fields=["state_id", "country_id"],
            offset=offset,
            limit=batch_size,
        )
        for p in partners:
            if p.get("country_id"):
                used_country_ids.add(p["country_id"][0])
            if p.get("state_id"):
                used_state_ids.add(p["state_id"][0])
        offset += batch_size

    # Comparar con mapeos
    unmapped_country_ids = used_country_ids - set(country_map.keys())
    unmapped_state_ids = used_state_ids - set(state_map.keys())

    # Reportar países sin mapeo usados en contactos
    if unmapped_country_ids:
        print(
            f"\n⚠️  {len(unmapped_country_ids)} PAÍSES usados en contactos SIN MAPEO v18:"
        )
        # Obtener nombres
        unmapped_country_records = odoo_v13.read(
            "res.country", list(unmapped_country_ids), ["name", "code"]
        )
        for c in unmapped_country_records:
            count = odoo_v13.search_count("res.partner", [("country_id", "=", c["id"])])
            print(
                f"   • [{c.get('code', '??')}] {c['name']} (ID v13: {c['id']}) — {count} contactos"
            )
    else:
        print("\n✅ Todos los países usados en contactos tienen mapeo v18.")

    # Reportar estados sin mapeo usados en contactos
    unmapped_state_records = []
    if unmapped_state_ids:
        print(
            f"\n⚠️  {len(unmapped_state_ids)} ESTADOS usados en contactos SIN MAPEO v18:"
        )
        unmapped_state_records = odoo_v13.read(
            "res.country.state",
            list(unmapped_state_ids),
            ["name", "code", "country_id"],
        )
        for s in unmapped_state_records:
            country_name = s["country_id"][1] if s.get("country_id") else "?"
            count = odoo_v13.search_count("res.partner", [("state_id", "=", s["id"])])
            print(
                f"   • {s['name']} ({s.get('code', '??')}) — País: {country_name} (ID v13: {s['id']}) — {count} contactos"
            )
    else:
        print("\n✅ Todos los estados usados en contactos tienen mapeo v18.")

    return (
        len(unmapped_country_ids),
        len(unmapped_state_ids),
        unmapped_state_records if unmapped_state_ids else [],
    )


# ── Fase 3b: Crear estados faltantes en v18 ─────────────────────────────────


def create_unmapped_states(
    unmapped_state_records, country_map, state_map, dry_run=False
):
    """
    Crea en v18 los estados que existen en v13 pero no tienen correspondencia.
    Actualiza state_map in-place con los nuevos IDs.

    Args:
        unmapped_state_records: lista de dicts de v13 con name, code, country_id
        country_map: dict {v13_country_id: v18_country_id}
        state_map: dict {v13_state_id: v18_state_id} - se actualiza in-place
        dry_run: si True, no crea nada

    Returns:
        int: cantidad de estados creados
    """
    print("\n" + "=" * 70)
    print("🆕 CREANDO ESTADOS FALTANTES EN v18")
    if dry_run:
        print("MODO: SIMULACIÓN (DRY RUN)")
    print("=" * 70)

    created = 0
    skipped = 0
    errors = 0

    for s in unmapped_state_records:
        v13_state_id = s["id"]
        name = s["name"]
        code = s.get("code", "")
        v13_country_id = s["country_id"][0] if s.get("country_id") else None
        country_name = s["country_id"][1] if s.get("country_id") else "?"

        if not v13_country_id:
            print(f"   ⚠️  Estado '{name}' sin país, omitido.")
            skipped += 1
            continue

        v18_country_id = country_map.get(v13_country_id)
        if not v18_country_id:
            print(f"   ⚠️  Estado '{name}' — país '{country_name}' no mapeado, omitido.")
            skipped += 1
            continue

        vals = {
            "name": name,
            "code": code or name[:3].upper(),
            "country_id": v18_country_id,
        }

        try:
            if dry_run:
                print(
                    f"   [DRY] Crearía estado: {name} ({code}) → País v18 ID {v18_country_id} ({country_name})"
                )
            else:
                new_id = odoo_v18.create("res.country.state", vals)
                state_map[v13_state_id] = new_id
                print(
                    f"   ✅ Creado: {name} ({code}) → v18 ID {new_id} (País: {country_name})"
                )
            created += 1
        except Exception as e:
            errors += 1
            print(f"   ❌ Error creando estado '{name}': {e}")

    print(f"\n   Resumen: {created} creados, {skipped} omitidos, {errors} errores")
    return created


# ── Fase 4: Migración ──────────────────────────────────────────────────────


def migrate_partner_location(
    batch_size=100, dry_run=False, limit=None, create_states=False
):
    print("=" * 70)
    print("MIGRANDO state_id, country_id, zip EN res.partner (v13 → v18)")
    if dry_run:
        print("MODO: SIMULACIÓN (DRY RUN)")
    print("=" * 70)

    # Fase 1 & 2: Construir mapeos
    country_map, unmapped_countries = build_country_map()
    state_map, unmapped_states = build_state_map(country_map)

    # Fase 3: Reporte de estados/países en contactos sin mapeo
    n_unmapped_countries, n_unmapped_states, unmapped_state_records = (
        report_unmapped_in_contacts(country_map, state_map, batch_size=500)
    )

    # Fase 3b: Crear estados faltantes si se solicita
    if n_unmapped_states > 0 and unmapped_state_records:
        if create_states:
            create_unmapped_states(
                unmapped_state_records, country_map, state_map, dry_run=dry_run
            )
        else:
            print(f"\n⚠️  Hay {n_unmapped_states} estados sin mapeo.")
            print("   Usa --create-states para crearlos automáticamente en v18.")
            if not dry_run:
                resp = input("   ¿Deseas crearlos ahora? (s/N): ").strip().lower()
                if resp == "s":
                    create_unmapped_states(
                        unmapped_state_records, country_map, state_map, dry_run=False
                    )

    if n_unmapped_countries > 0:
        print(f"\n⚠️  Hay {n_unmapped_countries} países sin mapeo.")
        print(
            "   Los contactos con estos países se procesarán pero el campo country_id no se actualizará."
        )
        if not dry_run:
            resp = input("   ¿Deseas continuar? (s/N): ").strip().lower()
            if resp != "s":
                print("   Cancelado por el usuario.")
                return

    # Fase 4: Iterar partners migrados
    print("\n" + "=" * 70)
    print("📝 ACTUALIZANDO PARTNERS")
    print("=" * 70)

    # Obtener todos los migration.tracking de res.partner
    tracking_domain = [("model_name", "=", "res.partner")]
    total = odoo_v18.search_count("migration.tracking", tracking_domain)

    if limit:
        total = min(total, limit)
        print(f"Limitado a {limit} registros.")

    print(f"Partners migrados encontrados: {total}")

    if total == 0:
        print("No se encontraron partners para procesar.")
        return

    processed = 0
    updated = 0
    skipped_empty = 0
    skipped_same = 0
    skipped_country_map = 0
    skipped_state_map = 0
    errors = 0

    offset = 0

    while offset < total:
        current_batch = min(batch_size, total - offset)
        trackings = odoo_v18.search_read(
            "migration.tracking",
            tracking_domain,
            fields=["v13_id", "v18_id"],
            offset=offset,
            limit=current_batch,
        )

        # Obtener datos de v13 en lote
        v13_ids = [t["v13_id"] for t in trackings]
        v13_partners = odoo_v13.read(
            "res.partner", v13_ids, ["state_id", "country_id", "zip"]
        )
        v13_map = {p["id"]: p for p in v13_partners}

        # Obtener datos actuales de v18 en lote
        v18_ids = [t["v18_id"] for t in trackings]
        v18_partners = odoo_v18.read(
            "res.partner", v18_ids, ["state_id", "country_id", "zip"]
        )
        v18_map = {p["id"]: p for p in v18_partners}

        for tracking in trackings:
            v13_id = tracking["v13_id"]
            v18_id = tracking["v18_id"]

            try:
                v13_partner = v13_map.get(v13_id)
                if not v13_partner:
                    errors += 1
                    continue

                v13_country_id = (
                    v13_partner["country_id"][0]
                    if v13_partner.get("country_id")
                    else False
                )
                v13_state_id = (
                    v13_partner["state_id"][0] if v13_partner.get("state_id") else False
                )
                v13_zip = v13_partner.get("zip") or False

                # Si los tres están vacíos, skip
                if not v13_country_id and not v13_state_id and not v13_zip:
                    skipped_empty += 1
                    processed += 1
                    continue

                # Traducir IDs
                vals = {}

                if v13_country_id:
                    mapped_country = country_map.get(v13_country_id)
                    if mapped_country:
                        vals["country_id"] = mapped_country
                    else:
                        skipped_country_map += 1
                else:
                    vals["country_id"] = False

                if v13_state_id:
                    mapped_state = state_map.get(v13_state_id)
                    if mapped_state:
                        vals["state_id"] = mapped_state
                    else:
                        skipped_state_map += 1
                else:
                    vals["state_id"] = False

                vals["zip"] = v13_zip

                # Comparar con valores actuales en v18
                v18_partner = v18_map.get(v18_id)
                if v18_partner:
                    current_country = (
                        v18_partner["country_id"][0]
                        if v18_partner.get("country_id")
                        else False
                    )
                    current_state = (
                        v18_partner["state_id"][0]
                        if v18_partner.get("state_id")
                        else False
                    )
                    current_zip = v18_partner.get("zip") or False

                    if (
                        vals.get("country_id") == current_country
                        and vals.get("state_id") == current_state
                        and vals.get("zip") == current_zip
                    ):
                        skipped_same += 1
                        processed += 1
                        continue

                # Solo escribir campos que realmente se van a actualizar
                write_vals = {k: v for k, v in vals.items() if v is not None}

                if not dry_run:
                    odoo_v18.write("res.partner", [v18_id], write_vals)

                updated += 1

                if dry_run and updated <= 10:
                    v13_country_name = (
                        v13_partner["country_id"][1]
                        if v13_partner.get("country_id")
                        else "-"
                    )
                    v13_state_name = (
                        v13_partner["state_id"][1]
                        if v13_partner.get("state_id")
                        else "-"
                    )
                    print(
                        f"   [DRY] Partner v13:{v13_id} → v18:{v18_id} | "
                        f"País: {v13_country_name} → ID {vals.get('country_id', '-')} | "
                        f"Estado: {v13_state_name} → ID {vals.get('state_id', '-')} | "
                        f"ZIP: {v13_zip}"
                    )

            except Exception as e:
                errors += 1
                print(f"\n❌ Error procesando partner v13:{v13_id} → v18:{v18_id}: {e}")

            processed += 1
            if processed % 200 == 0 or processed == total:
                print(f"Progreso: {processed}/{total}")

        offset += batch_size

    # Resumen final
    print("\n" + "=" * 70)
    print("RESUMEN")
    print("=" * 70)
    print(f"Total procesados:                {processed}")
    print(f"Actualizados:                    {updated}")
    print(f"Sin ubicación (vacíos):          {skipped_empty}")
    print(f"Ya coinciden (sin cambios):      {skipped_same}")
    print(f"País sin mapeo (no actualizado): {skipped_country_map}")
    print(f"Estado sin mapeo (no actualizado):{skipped_state_map}")
    print(f"Errores:                         {errors}")
    print("=" * 70)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Migrar state_id, country_id y zip de res.partner de v13 a v18"
    )
    parser.add_argument("--batch-size", type=int, default=100, help="Tamaño del lote")
    parser.add_argument("--dry-run", action="store_true", help="No aplicar cambios")
    parser.add_argument("--limit", type=int, help="Límite de registros a procesar")
    parser.add_argument(
        "--create-states", action="store_true", help="Crear estados faltantes en v18"
    )

    args = parser.parse_args()

    try:
        migrate_partner_location(
            batch_size=args.batch_size,
            dry_run=args.dry_run,
            limit=args.limit,
            create_states=args.create_states,
        )
    except KeyboardInterrupt:
        print("\nProceso interrumpido por el usuario.")
        sys.exit(0)
    except Exception as e:
        print(f"\nError fatal: {e}")
        import traceback

        traceback.print_exc()
        sys.exit(1)
