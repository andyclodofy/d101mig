"""
Migra el campo user_id (Comercial) de res.partner desde Odoo v13 a Odoo v18.

Utiliza 'migration.tracking' en v18 para encontrar la correspondencia entre:
1. res.partner v13 -> res.partner v18
2. res.users v13 -> res.users v18 (el campo user_id)

Autor: andyengit (adaptado por Antigravity)
"""

import argparse
import sys
from connections import odoo_v13, odoo_v18
from migration_utils import get_v18_id


def migrate_partner_users(batch_size=100, dry_run=False, limit=None):
    print("=" * 70)
    print(f"MIGRANDO user_id EN res.partner (v13 -> v18)")
    if dry_run:
        print("MODO: SIMULACIÓN (DRY RUN)")
    print("=" * 70)

    # 1. Obtener socios en v13 que tienen user_id
    domain = [("user_id", "!=", False)]
    total_v13 = odoo_v13.search_count("res.partner", domain)

    if limit:
        total_v13 = min(total_v13, limit)
        print(f"Limitado a {limit} registros.")

    print(f"Socios con comercial encontrados en v13: {total_v13}")

    if total_v13 == 0:
        print("No se encontraron socios para procesar.")
        return

    processed = 0
    updated = 0
    skipped_mapping = 0
    skipped_user_mapping = 0
    errors = 0

    # Procesar en lotes
    offset = 0

    while offset < total_v13:
        current_batch_limit = min(batch_size, total_v13 - offset)
        v13_partners = odoo_v13.search_read(
            "res.partner",
            domain,
            fields=["user_id"],
            offset=offset,
            limit=current_batch_limit,
        )

        for v13_partner in v13_partners:
            v13_id = v13_partner["id"]
            # user_id en Odoo es un [id, name]
            v13_user_id = v13_partner["user_id"][0]
            v13_user_name = v13_partner["user_id"][1]

            try:
                # 2. Buscar correspondencia del Partner en v18
                v18_partner_id = get_v18_id(v13_id, "res.partner")
                if not v18_partner_id:
                    skipped_mapping += 1
                    continue

                # 3. Buscar correspondencia del Usuario en v18
                v18_user_id = get_v18_id(v13_user_id, "res.users")
                if not v18_user_id:
                    skipped_user_mapping += 1
                    # print(f"⚠️ Usuario v13 ID {v13_user_id} ({v13_user_name}) no encontrado en v18.")
                    continue

                # 4. Verificar si ya tiene el mismo comercial en v18 (opcional, pero ahorra llamadas)
                v18_partner = odoo_v18.read(
                    "res.partner", [v18_partner_id], ["user_id"]
                )
                if v18_partner and v18_partner[0]["user_id"]:
                    current_v18_user_id = v18_partner[0]["user_id"][0]
                    if current_v18_user_id == v18_user_id:
                        # Ya está actualizado
                        continue

                # 5. Actualizar en v18
                if not dry_run:
                    odoo_v18.write(
                        "res.partner", [v18_partner_id], {"user_id": v18_user_id}
                    )

                updated += 1

            except Exception as e:
                errors += 1
                print(f"\n❌ Error procesando socio v13 {v13_id}: {e}")

            processed += 1
            if processed % 50 == 0 or processed == total_v13:
                print(f"Progreso: {processed}/{total_v13}")

        offset += batch_size

    # Resumen final
    print("\n" + "=" * 70)
    print("RESUMEN")
    print("=" * 70)
    print(f"Total procesados (intentados): {processed}")
    print(f"Total actualizados: {updated}")
    print(f"Socios v13 no encontrados en v18: {skipped_mapping}")
    print(f"Usuarios v13 no encontrados en v18: {skipped_user_mapping}")
    print(f"Errores: {errors}")
    print("=" * 70)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Migrar user_id de res.partner de v13 a v18"
    )
    parser.add_argument("--batch-size", type=int, default=100, help="Tamaño del lote")
    parser.add_argument("--dry-run", action="store_true", help="No aplicar cambios")
    parser.add_argument("--limit", type=int, help="Límite de registros a procesar")

    args = parser.parse_args()

    try:
        migrate_partner_users(
            batch_size=args.batch_size, dry_run=args.dry_run, limit=args.limit
        )
    except KeyboardInterrupt:
        print("\nProceso interrumpido por el usuario.")
        sys.exit(0)
    except Exception as e:
        print(f"\nError fatal: {e}")
        sys.exit(1)
