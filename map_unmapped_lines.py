"""
Script para mapear las líneas de sale.subscription.line en v18 que NO tienen
tracking en migration.tracking, pero cuya suscripción padre SÍ tiene tracking.

Estrategia:
  1. Obtener líneas sin tracking (excluyendo TEMPLATE_MONTHLY_STR)
  2. Para cada línea, buscar la suscripción v18 → contrato v13 via tracking
  3. Obtener las líneas del contrato v13
  4. Emparejar por producto (usando x_v13_id o nombre)
  5. Crear migration.tracking para las coincidencias

Uso:
    python3 map_unmapped_lines.py [--dry-run] [--limit N]
"""

import sys
import os
import argparse

sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from connections import odoo_v13, odoo_v18

BATCH_SIZE = 200
LINE_MODEL = "sale.subscription.line"
TRACKING_MODEL = "migration.tracking"
V13_LINE_MODEL = "contract.line"
V13_CONTRACT_MODEL = "contract.contract"


def main():
    parser = argparse.ArgumentParser(
        description="Mapea líneas de suscripción sin tracking"
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Solo muestra lo que se haría, sin crear tracking.",
    )
    parser.add_argument("--limit", type=int, default=None, help="Límite de líneas.")
    args = parser.parse_args()
    dry_run = args.dry_run

    print("=" * 70)
    print("MAPEANDO LÍNEAS SIN TRACKING")
    if dry_run:
        print(">>> MODO DRY-RUN <<<")
    print("=" * 70)

    # ── Paso 1: Obtener IDs sin tracking ────────────────────────────────
    print("\n[1/5] Obteniendo líneas sin tracking...")
    all_v18_line_ids = set(odoo_v18.search(LINE_MODEL, [], order="id asc"))
    print(f"  Total líneas v18: {len(all_v18_line_ids)}")

    tracking_domain = [("model_name", "=", LINE_MODEL)]
    tracking_count = odoo_v18.search_count(TRACKING_MODEL, tracking_domain)
    tracked_v18_ids = set()
    for offset in range(0, tracking_count, BATCH_SIZE):
        batch = odoo_v18.search_read(
            TRACKING_MODEL,
            tracking_domain,
            fields=["v18_id"],
            offset=offset,
            limit=BATCH_SIZE,
        )
        tracked_v18_ids.update(t["v18_id"] for t in batch)

    unmapped_ids = sorted(all_v18_line_ids - tracked_v18_ids)
    print(f"  Líneas sin tracking: {len(unmapped_ids)}")

    # ── Paso 2: Leer datos de las líneas sin tracking ───────────────────
    print("\n[2/5] Leyendo datos de líneas sin tracking...")
    unmapped_lines = []
    for offset in range(0, len(unmapped_ids), BATCH_SIZE):
        batch_ids = unmapped_ids[offset : offset + BATCH_SIZE]
        data = odoo_v18.read(
            LINE_MODEL,
            batch_ids,
            [
                "id",
                "product_id",
                "price_unit",
                "product_uom_qty",
                "discount",
                "sale_subscription_id",
            ],
        )
        unmapped_lines.extend(data)

    # Filtrar: solo líneas cuya suscripción tiene nombre V13/SUB (no TEMPLATE_MONTHLY_STR)
    v13_sub_lines = []
    str_lines = []
    for line in unmapped_lines:
        sub = line.get("sale_subscription_id")
        if sub and "V13/SUB" in sub[1]:
            v13_sub_lines.append(line)
        else:
            str_lines.append(line)

    print(f"  Líneas de V13/SUB (a mapear): {len(v13_sub_lines)}")
    print(f"  Líneas STR (excluidas):       {len(str_lines)}")

    if args.limit:
        v13_sub_lines = v13_sub_lines[: args.limit]

    # ── Paso 3: Agrupar por suscripción y buscar contratos v13 ──────────
    print("\n[3/5] Buscando contratos v13 via migration.tracking de suscripciones...")
    # Agrupar líneas por sale_subscription_id
    sub_groups = {}
    for line in v13_sub_lines:
        sub_id = line["sale_subscription_id"][0]
        sub_name = line["sale_subscription_id"][1]
        sub_groups.setdefault(sub_id, {"name": sub_name, "lines": []})
        sub_groups[sub_id]["lines"].append(line)

    print(f"  Suscripciones únicas a buscar: {len(sub_groups)}")

    # Para cada suscripción, buscar el v13 contract.contract ID
    sub_to_v13_contract = {}
    for sub_id in sub_groups:
        tracking = odoo_v18.search_read(
            TRACKING_MODEL,
            [("model_name", "=", "sale.subscription"), ("v18_id", "=", sub_id)],
            fields=["v13_id"],
            limit=1,
        )
        if tracking:
            sub_to_v13_contract[sub_id] = tracking[0]["v13_id"]

    found = len(sub_to_v13_contract)
    not_found = len(sub_groups) - found
    print(f"  Contratos v13 encontrados: {found}")
    if not_found:
        print(f"  ⚠️ Suscripciones sin contrato v13: {not_found}")
        for sub_id in sub_groups:
            if sub_id not in sub_to_v13_contract:
                print(f"     - {sub_groups[sub_id]['name']} (v18 ID={sub_id})")

    # ── Paso 4: Para cada suscripción, obtener líneas v13 y emparejar ───
    print("\n[4/5] Emparejando líneas v18 con contract.line v13...")

    # Primero, necesitamos saber el product.product v13 de cada producto v18
    # Los productos v18 tienen x_v13_id que apunta al product.product v13
    v18_product_ids = set()
    for line in v13_sub_lines:
        if line.get("product_id"):
            v18_product_ids.add(line["product_id"][0])

    # Leer x_v13_id de los productos v18
    product_v18_to_v13 = {}
    if v18_product_ids:
        v18_product_ids_list = list(v18_product_ids)
        for offset in range(0, len(v18_product_ids_list), BATCH_SIZE):
            batch_ids = v18_product_ids_list[offset : offset + BATCH_SIZE]
            products = odoo_v18.read("product.product", batch_ids, ["id", "x_v13_id"])
            for p in products:
                if p.get("x_v13_id"):
                    product_v18_to_v13[p["id"]] = p["x_v13_id"]
    print(
        f"  Productos v18 con x_v13_id: {len(product_v18_to_v13)}/{len(v18_product_ids)}"
    )

    # También buscar via migration.tracking de product.product
    products_without_xv13 = v18_product_ids - set(product_v18_to_v13.keys())
    if products_without_xv13:
        print(
            f"  Buscando {len(products_without_xv13)} productos sin x_v13_id via tracking..."
        )
        for pid in products_without_xv13:
            pt = odoo_v18.search_read(
                TRACKING_MODEL,
                [("model_name", "=", "product.product"), ("v18_id", "=", pid)],
                fields=["v13_id"],
                limit=1,
            )
            if pt:
                product_v18_to_v13[pid] = pt[0]["v13_id"]
        print(
            f"  Productos mapeados total: {len(product_v18_to_v13)}/{len(v18_product_ids)}"
        )

    # Ahora emparejar por suscripción
    matched = 0
    unmatched = 0
    to_create = []  # (v18_line_id, v13_line_id)

    for sub_id, group in sub_groups.items():
        v13_contract_id = sub_to_v13_contract.get(sub_id)
        if not v13_contract_id:
            print(f"\n  ⚠️ Suscripción {group['name']}: sin contrato v13, saltando")
            unmatched += len(group["lines"])
            continue

        # Obtener líneas del contrato v13
        v13_line_ids = odoo_v13.search(
            V13_LINE_MODEL, [("contract_id", "=", v13_contract_id)]
        )
        v13_lines = []
        if v13_line_ids:
            v13_lines = odoo_v13.read(
                V13_LINE_MODEL,
                v13_line_ids,
                ["id", "product_id", "quantity", "price_unit", "discount"],
            )

        # Crear mapa de product_id v13 → líneas v13
        # Puede haber varias líneas con el mismo producto
        v13_by_product = {}
        for v13_line in v13_lines:
            if v13_line.get("product_id"):
                pid = v13_line["product_id"][0]
                v13_by_product.setdefault(pid, []).append(v13_line)

        # IDs de líneas v13 que ya están en tracking (para no duplicar)
        already_tracked_v13 = set()
        existing_tracking = odoo_v18.search_read(
            TRACKING_MODEL,
            [("model_name", "=", LINE_MODEL), ("v13_id", "in", v13_line_ids)],
            fields=["v13_id"],
        )
        for et in existing_tracking:
            already_tracked_v13.add(et["v13_id"])

        print(
            f"\n  Suscripción {group['name']} (v18={sub_id}, v13 contract={v13_contract_id}):"
        )
        print(f"    Líneas v18 sin tracking: {len(group['lines'])}")
        print(f"    Líneas v13 en contrato:  {len(v13_lines)}")
        print(f"    Líneas v13 ya tracked:   {len(already_tracked_v13)}")

        for v18_line in group["lines"]:
            v18_prod_id = (
                v18_line["product_id"][0] if v18_line.get("product_id") else None
            )
            v18_prod_name = (
                v18_line["product_id"][1] if v18_line.get("product_id") else "?"
            )
            v13_prod_id = product_v18_to_v13.get(v18_prod_id) if v18_prod_id else None

            if not v13_prod_id:
                print(
                    f"    ❌ Línea v18 {v18_line['id']}: producto {v18_prod_name} → sin mapeo a v13"
                )
                unmatched += 1
                continue

            candidates = v13_by_product.get(v13_prod_id, [])
            # Filtrar candidatos que no estén ya tracked
            available = [c for c in candidates if c["id"] not in already_tracked_v13]

            if not available:
                print(
                    f"    ❌ Línea v18 {v18_line['id']}: producto v13={v13_prod_id} → "
                    f"sin líneas v13 disponibles (total: {len(candidates)}, "
                    f"ya tracked: {len(candidates) - len(available)})"
                )
                unmatched += 1
                continue

            # Si hay varias, intentar emparejar por cantidad + precio
            best_match = None
            for cand in available:
                if (
                    cand.get("quantity") == v18_line.get("product_uom_qty")
                    and cand.get("price_unit") == v18_line.get("price_unit")
                    and cand.get("discount") == v18_line.get("discount")
                ):
                    best_match = cand
                    break

            # Si no hay match exacto, tomar el primero disponible
            if not best_match:
                best_match = available[0]
                print(
                    f"    ⚠️ Línea v18 {v18_line['id']}: match por producto (no exacto), "
                    f"v13 line={best_match['id']}"
                )
            else:
                print(
                    f"    ✅ Línea v18 {v18_line['id']}: match exacto, "
                    f"v13 line={best_match['id']}"
                )

            to_create.append((v18_line["id"], best_match["id"]))
            already_tracked_v13.add(best_match["id"])
            matched += 1

    # ── Paso 5: Crear tracking ──────────────────────────────────────────
    print(f"\n{'=' * 70}")
    print(
        f"[5/5] {'Simulando' if dry_run else 'Creando'} registros en migration.tracking"
    )
    print(f"{'=' * 70}")
    print(f"  Matches encontrados:   {matched}")
    print(f"  Sin match:             {unmatched}")

    created = 0
    errors = 0
    for v18_id, v13_id in to_create:
        if dry_run:
            print(f"  🔍 Crearía tracking: v18={v18_id} ↔ v13={v13_id}")
            created += 1
        else:
            try:
                odoo_v18.create(
                    TRACKING_MODEL,
                    {
                        "model_name": LINE_MODEL,
                        "v18_id": v18_id,
                        "v13_id": v13_id,
                    },
                )
                print(f"  ✅ Tracking creado: v18={v18_id} ↔ v13={v13_id}")
                created += 1
            except Exception as e:
                print(f"  ❌ Error creando tracking v18={v18_id}: {e}")
                errors += 1

    print(f"\n{'=' * 70}")
    print("RESUMEN")
    print(f"{'=' * 70}")
    print(f"  Líneas sin tracking (V13/SUB): {len(v13_sub_lines)}")
    print(f"  Matches encontrados:           {matched}")
    print(f"  Sin match:                     {unmatched}")
    print(f"  Tracking {'simulados' if dry_run else 'creados'}:           {created}")
    if errors:
        print(f"  Errores:                       {errors}")

    if dry_run and created > 0:
        print("\n>>> Ejecuta sin --dry-run para crear los tracking <<<")


if __name__ == "__main__":
    main()
