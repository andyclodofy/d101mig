# -*- coding: utf-8 -*-
"""
Migra adjuntos (ir.attachment) de tipo PDF vinculados a res.partner
desde Odoo v13 a Odoo v18.

Solo migra adjuntos que:
- Tienen mimetype 'application/pdf'
- Están vinculados al modelo 'res.partner'
- Su partner ya fue migrado (via migration.tracking)

Idempotente: puede re-ejecutarse sin duplicar registros.

Autor: andyengit
Mantenedor: andyengit
"""

import argparse
import sys
from connections import odoo_v13, odoo_v18
from migration_utils import get_v18_id


def migrate_attachments(batch_size=50, dry_run=False, limit=None):
    print("=" * 70)
    print("MIGRACIÓN DE ADJUNTOS PDF (ir.attachment) DE res.partner")
    if dry_run:
        print("MODO: SIMULACIÓN (DRY RUN)")
    print("=" * 70)

    # 1. Contar adjuntos elegibles en v13
    domain_v13 = [
        ("res_model", "=", "res.partner"),
        ("mimetype", "=", "application/pdf"),
    ]
    total_v13 = odoo_v13.search_count("ir.attachment", domain_v13)
    print(f"\nAdjuntos PDF de res.partner en v13: {total_v13}")

    if total_v13 == 0:
        print("No se encontraron adjuntos para procesar.")
        return

    # 2. Obtener adjuntos ya migrados en v18 (para idempotencia)
    print("Verificando adjuntos ya migrados...")
    already_migrated = odoo_v18.search_read(
        "migration.tracking",
        [("model_name", "=", "ir.attachment")],
        fields=["v13_id"],
    )
    migrated_v13_ids = {m["v13_id"] for m in already_migrated}
    print(f"Ya migrados (previo): {len(migrated_v13_ids)}")

    # Contadores
    processed = 0
    created = 0
    skipped_already = 0
    skipped_no_partner = 0
    skipped_no_data = 0
    errors = 0
    error_details = []

    effective_total = min(total_v13, limit) if limit else total_v13
    if limit:
        print(f"Limitado a {limit} registros.")

    print(f"\nProcesando...\n")

    # 3. Procesar en lotes
    offset = 0

    while processed < effective_total:
        current_batch_limit = min(batch_size, effective_total - processed)

        # Leer lote de adjuntos de v13 (sin datas aún, para ser eficientes)
        v13_attachments = odoo_v13.search_read(
            "ir.attachment",
            domain_v13,
            fields=["id", "name", "res_id", "mimetype", "type", "description"],
            offset=offset,
            limit=current_batch_limit,
        )

        if not v13_attachments:
            break

        for att in v13_attachments:
            v13_att_id = att["id"]
            v13_partner_id = att["res_id"]

            try:
                # Ya migrado?
                if v13_att_id in migrated_v13_ids:
                    skipped_already += 1
                    processed += 1
                    continue

                # Buscar partner en v18
                v18_partner_id = get_v18_id(v13_partner_id, "res.partner")
                if not v18_partner_id:
                    skipped_no_partner += 1
                    processed += 1
                    continue

                if not dry_run:
                    # Leer contenido binario (solo cuando vamos a crear)
                    att_data = odoo_v13.read("ir.attachment", [v13_att_id], ["datas"])

                    if not att_data or not att_data[0].get("datas"):
                        skipped_no_data += 1
                        processed += 1
                        continue

                    # Preparar valores para v18
                    vals = {
                        "name": att["name"],
                        "type": att.get("type", "binary"),
                        "res_model": "res.partner",
                        "res_id": v18_partner_id,
                        "mimetype": att["mimetype"],
                        "datas": att_data[0]["datas"],
                    }

                    if att.get("description"):
                        vals["description"] = att["description"]

                    # Crear adjunto en v18
                    new_id = odoo_v18.create("ir.attachment", vals)

                    # Registrar en migration.tracking
                    odoo_v18.create(
                        "migration.tracking",
                        {
                            "name": f"ir.attachment:{v13_att_id}",
                            "model_name": "ir.attachment",
                            "v13_id": v13_att_id,
                            "v18_id": new_id,
                        },
                    )

                    print(
                        f"  ✓ '{att['name']}' (v13:{v13_att_id} → v18:{new_id}) "
                        f"partner v18:{v18_partner_id}"
                    )
                else:
                    print(
                        f"  [DRY] '{att['name']}' (v13:{v13_att_id}) "
                        f"→ partner v18:{v18_partner_id}"
                    )

                created += 1

            except Exception as e:
                errors += 1
                error_msg = f"[{v13_att_id}] {att.get('name', '?')}: {str(e)[:100]}"
                error_details.append(error_msg)
                print(f"  ✗ {error_msg}")

            processed += 1
            if processed % 50 == 0 or processed == effective_total:
                print(f"  Progreso: {processed}/{effective_total}")

        offset += current_batch_limit

    # Resumen final
    print("\n" + "=" * 70)
    print("RESUMEN")
    print("=" * 70)
    print(f"Total adjuntos PDF de res.partner en v13: {total_v13}")
    print(f"Ya migrados (previo):                     {skipped_already}")
    print(f"Migrados ahora:                           {created}")
    print(f"Saltados (partner no migrado):             {skipped_no_partner}")
    print(f"Saltados (sin datos binarios):             {skipped_no_data}")
    print(f"Errores:                                  {errors}")
    print(f"Total procesados:                         {processed}")
    if dry_run:
        print("\n⚠️  MODO DRY RUN: No se crearon registros.")
    print("=" * 70)

    if error_details:
        print("\nPrimeros 10 errores:")
        for err in error_details[:10]:
            print(f"  - {err}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Migrar adjuntos PDF de res.partner de v13 a v18"
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=50,
        help="Tamaño del lote (default: 50, más bajo por el peso de los binarios)",
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="Simular sin aplicar cambios"
    )
    parser.add_argument("--limit", type=int, help="Límite de registros a procesar")

    args = parser.parse_args()

    try:
        migrate_attachments(
            batch_size=args.batch_size,
            dry_run=args.dry_run,
            limit=args.limit,
        )
    except KeyboardInterrupt:
        print("\nProceso interrumpido por el usuario.")
        sys.exit(0)
    except Exception as e:
        print(f"\nError fatal: {e}")
        sys.exit(1)
