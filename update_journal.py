"""
Actualiza el campo journal_id en sale.subscription (v18)
con el journal_id de contract.contract (v13), usando el mapeo
de diarios definido en mappings.json.

Autor: andyengit
Mantenedor: andyengit
"""

import json
from connections import odoo_v13, odoo_v18


def load_journal_mapping() -> dict:
    """
    Carga el mapeo de diarios desde mappings.json.

    Returns:
        dict: Mapeo de v13_id -> v18_id para journals
    """
    with open("mappings.json", "r") as f:
        mappings = json.load(f)

    journal_map = {}
    for key, journal in mappings["journals"].items():
        journal_map[journal["v13_id"]] = journal["v18_id"]

    return journal_map


def update_journal_ids():
    """
    Para todos los contratos migrados:
    1. Obtiene el journal_id de contract.contract en v13
    2. Busca el ID correspondiente en v18 usando mappings.json
    3. Actualiza journal_id en sale.subscription en v18
    """
    print("=" * 70)
    print("ACTUALIZANDO journal_id EN sale.subscription (v18)")
    print("=" * 70)

    # Cargar mapeo de diarios
    journal_map = load_journal_mapping()
    print(f"\nDiarios mapeados: {len(journal_map)}")

    # Obtener todos los contratos migrados
    total = odoo_v18.search_count(
        "migration.tracking", [("model_name", "=", "sale.subscription")]
    )
    print(f"Contratos migrados encontrados: {total}")

    if total == 0:
        print("No hay contratos migrados.")
        return

    migrated_contracts = odoo_v18.search_read(
        "migration.tracking",
        [("model_name", "=", "sale.subscription")],
        fields=["v13_id", "v18_id"],
    )

    updated = 0
    skipped = 0
    errors = 0
    not_mapped = 0

    for migrated in migrated_contracts:
        try:
            v13_contract_id = migrated["v13_id"]
            v18_contract_id = migrated["v18_id"]

            # Obtener journal_id de v13
            v13_contract = odoo_v13.read(
                "contract.contract",
                [v13_contract_id],
                ["journal_id"],
            )

            if not v13_contract or not v13_contract[0].get("journal_id"):
                skipped += 1
                print(f"  SKIP: Contrato v13 {v13_contract_id} sin journal_id")
                continue

            v13_journal_id = v13_contract[0]["journal_id"][0]  # (id, name) tuple

            # Buscar el journal_id mapeado en v18
            v18_journal_id = journal_map.get(v13_journal_id)

            if v18_journal_id is None:
                not_mapped += 1
                v13_journal_name = v13_contract[0]["journal_id"][1]
                print(
                    f"  SIN MAPEO: journal v13 ID={v13_journal_id} "
                    f"({v13_journal_name}) no está en mappings.json"
                )
                continue

            # Verificar que el contrato v18 existe
            v18_contract = odoo_v18.read(
                "sale.subscription", [v18_contract_id], ["journal_id"]
            )

            if not v18_contract:
                print(f"  ERROR: Contrato v18 {v18_contract_id} no encontrado")
                errors += 1
                continue

            # Actualizar journal_id en v18
            odoo_v18.write(
                "sale.subscription",
                [v18_contract_id],
                {"journal_id": v18_journal_id},
            )

            updated += 1
            v13_journal_name = v13_contract[0]["journal_id"][1]
            current_journal = v18_contract[0].get("journal_id")
            current_name = current_journal[1] if current_journal else "Sin diario"
            print(
                f"  OK: v18 #{v18_contract_id} | "
                f"journal v13: {v13_journal_id} ({v13_journal_name}) -> "
                f"journal v18: {v18_journal_id} | "
                f"anterior: {current_name}"
            )

            if updated % 50 == 0:
                print(f"\n  --- Progreso: {updated}/{total} actualizados ---\n")

        except Exception as e:
            errors += 1
            print(
                f"  ERROR: Contrato v13={migrated.get('v13_id')} "
                f"v18={migrated.get('v18_id')}: {e}"
            )

    # Resumen
    print("\n" + "=" * 70)
    print("RESUMEN")
    print("=" * 70)
    print(f"Total contratos migrados: {total}")
    print(f"Actualizados:             {updated}")
    print(f"Sin journal_id en v13:    {skipped}")
    print(f"Sin mapeo en mappings:    {not_mapped}")
    print(f"Errores:                  {errors}")


if __name__ == "__main__":
    update_journal_ids()
