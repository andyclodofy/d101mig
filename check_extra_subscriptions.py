"""
Script para identificar suscripciones en Odoo 18 que NO están en el archivo Excel.
Esto incluye:
1. Suscripciones migradas cuyo ID v13 original no está en el Excel.
2. Suscripciones nativas de v18 (no migradas, sin registro en migration.tracking).

Uso:
    python3 check_extra_subscriptions.py
"""

import sys
import os
import pandas as pd
from typing import Dict, List, Set

# Add parent directory to path
sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), ".")))

from connections import odoo_v18
from migration_utils import MODEL_MAP_V13_TO_V18, get_v18_model

# Configuración
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
EXCEL_FILENAME = "contract.contract-rels20260210 modificado última versión.xlsx"
EXCEL_FILE = os.path.join(SCRIPT_DIR, EXCEL_FILENAME)
OUTPUT_FILENAME = "extra_subscriptions_v18.xlsx"
OUTPUT_FILE = os.path.join(SCRIPT_DIR, OUTPUT_FILENAME)


def get_all_v18_subscriptions() -> List[Dict]:
    """Obtiene todas las suscripciones de v18."""
    print("Obteniendo todas las suscripciones de v18...")
    # Obtenemos id, name (código), y partner_id para referencia
    return odoo_v18.search_read(
        "sale.subscription", [], ["id", "name", "partner_id", "date_start"]
    )


def get_migration_mapping() -> Dict[int, int]:
    """
    Obtiene el mapeo v18_id -> v13_id para todas las suscripciones migradas.
    Retorna dict {v18_id: v13_id}
    """
    print("Obteniendo mapeo de migración (tracking)...")
    v18_model = "sale.subscription"  # El nombre guardado en tracking

    # Buscar todos los registros de tracking para este modelo
    domain = [("model_name", "=", v18_model)]
    # Podría ser mucha data, traer solo campos necesarios
    tracking_records = odoo_v18.search_read(
        "migration.tracking", domain, ["v18_id", "v13_id"]
    )

    mapping = {}
    for rec in tracking_records:
        mapping[rec["v18_id"]] = rec["v13_id"]

    print(f"  Mapeos encontrados: {len(mapping)}")
    return mapping


def check_extra_subscriptions():
    print("=" * 70)
    print("BUSCANDO SUSCRIPCIONES EXTRA EN ODOO 18")
    print(f"Excel referencia: {EXCEL_FILE}")
    print("=" * 70)

    # 1. Leer Excel (Source of Truth)
    try:
        df = pd.read_excel(EXCEL_FILE)
    except FileNotFoundError:
        print(f"Error: No se encuentra el archivo {EXCEL_FILE}")
        return

    if "ID" not in df.columns:
        print("Error: Falta columna 'ID' en Excel")
        return

    # Valid v13 IDs set
    valid_v13_ids: Set[int] = set(df["ID"].dropna().astype(int).tolist())
    print(f"IDs válidos en Excel: {len(valid_v13_ids)}")

    # 2. Obtener datos de v18
    v18_subs = get_all_v18_subscriptions()
    print(f"Suscripciones en v18: {len(v18_subs)}")

    # 3. Obtener mapeo
    tracking_map = get_migration_mapping()

    # 4. Comparar
    extra_subs = []

    count_migrated_ok = 0
    count_extra_migrated = 0
    count_extra_native = 0

    print("Analizando...")
    for sub in v18_subs:
        v18_id = sub["id"]
        v13_origin_id = tracking_map.get(v18_id)

        is_extra = False
        reason = ""

        if v13_origin_id:
            # Es una suscripción migrada
            if v13_origin_id not in valid_v13_ids:
                is_extra = True
                reason = "Migrado (No en Excel)"
                count_extra_migrated += 1
            else:
                count_migrated_ok += 1
        else:
            # No tiene registro de migración
            is_extra = True
            reason = "Nativo v18 (No migrado)"
            count_extra_native += 1

        if is_extra:
            partner_name = sub["partner_id"][1] if sub["partner_id"] else ""
            extra_subs.append(
                {
                    "v18_id": v18_id,
                    "name": sub["name"],
                    "partner": partner_name,
                    "date_start": sub["date_start"],
                    "v13_origin_id": v13_origin_id if v13_origin_id else "N/A",
                    "reason": reason,
                }
            )

    # 5. Reportar
    print("\n" + "-" * 70)
    print("RESULTADOS")
    print("-" * 70)
    print(f"Total en v18: {len(v18_subs)}")
    print(f"Correctos (en Excel): {count_migrated_ok}")
    print(f"Extra - Migrados no en Excel: {count_extra_migrated}")
    print(f"Extra - Nativos v18: {count_extra_native}")
    print(f"Total Extra: {len(extra_subs)}")

    if extra_subs:
        df_extra = pd.DataFrame(extra_subs)
        print(f"\nGuardando reporte en {OUTPUT_FILE}...")
        df_extra.to_excel(OUTPUT_FILE, index=False)
        print("Guardado.")
    else:
        print("\n¡Excelente! No se encontraron suscripciones extra.")


if __name__ == "__main__":
    check_extra_subscriptions()
