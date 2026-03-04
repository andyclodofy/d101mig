"""
Actualiza el campo distributor_id en sale.subscription (v18)
con el invoice_partner_id de contract.contract (v13)

VERSION OPTIMIZADA - Consultas en lote

Autor: andyengit
Mantenedor: andyengit
"""

from connections import odoo_v13, odoo_v18
from migration_utils import get_v18_id
from datetime import datetime

BATCH_SIZE = 500


def update_distributor_ids():
    """
    Para todos los contratos migrados:
    1. Obtiene el invoice_partner_id de v13 (en lote)
    2. Busca los IDs correspondientes en v18 (en lote)
    3. Actualiza distributor_id en v18
    """
    print("=" * 70)
    print("ACTUALIZANDO distributor_id EN sale.subscription (v18)")
    print("=" * 70)

    # 1. Contar total de contratos migrados
    total = odoo_v18.search_count(
        "migration.tracking", [("model_name", "=", "sale.subscription")]
    )
    print(f"\nContratos migrados encontrados: {total}")

    if total == 0:
        print("No hay contratos migrados.")
        return

    updated = 0

    # 1. Obtener lote de contratos migrados
    migrated_contracts = odoo_v18.search_read(
        "migration.tracking",
        [("model_name", "=", "sale.subscription")],
        fields=["v13_id", "v18_id"],
    )

    for migrated_contract in migrated_contracts:
        try:
            v13_contract_id = migrated_contract["v13_id"]
            v18_contract_id = migrated_contract["v18_id"]

            # 2. Obtener invoice_partner_id de v13
            v13_contract = odoo_v13.read(
                "contract.contract",
                [v13_contract_id],
                ["recurring_next_date", "date_start"],
            )

            v18_contract = odoo_v18.read(
                "sale.subscription", [v18_contract_id], ["stage_id"]
            )
            if len(v18_contract) == 0:
                print(f"Contrato v18 {v18_contract_id} no encontrado.")
                continue

            # 2026-02-25 to date format -> 2026-02-25T00:00:00
            date_start = v13_contract[0]["date_start"]
            recurring_next_date = v13_contract[0]["recurring_next_date"]

            vals = {
                "recurring_next_date": recurring_next_date,
                "date_start": date_start,
            }

            if v18_contract[0]["stage_id"][0] == 1:
                odoo_v18.write(
                    "sale.subscription",
                    [v18_contract_id],
                    {"stage_id": 3},
                )
            odoo_v18.write(
                "sale.subscription",
                [v18_contract_id],
                vals,
            )
            print(f"{v18_contract_id} -> {recurring_next_date} -> {date_start}")

            updated += 1
            print(f"Updated {updated} of {total}")
        except Exception as e:
            print(f"Error al actualizar contrato : {e}")

    # Resumen
    print("\n" + "=" * 70)
    print("RESUMEN")
    print("=" * 70)
    print(f"Total contratos migrados: {total}")


if __name__ == "__main__":
    update_distributor_ids()
