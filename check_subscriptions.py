"""
Script para verificar la existencia de suscripciones (contratos v13) en Odoo 18.
Lee el archivo Excel y verifica si cada contrato tiene un ID correspondiente en v18.
VERSION OPTIMIZADA: Usa búsquedas en lote.

Uso:
    python3 check_subscriptions.py [--limit N]
"""

import sys
import os
import argparse
import pandas as pd
from typing import Optional, List, Dict

# Add parent directory to path to allow running from script location if needed
sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), ".")))

from connections import odoo_v18
from migration_utils import MODEL_MAP_V13_TO_V18

# Configuración
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
EXCEL_FILENAME = "contract.contract-rels20260210 modificado última versión.xlsx"
EXCEL_FILE = os.path.join(SCRIPT_DIR, EXCEL_FILENAME)
OUTPUT_FILENAME = "analysis_subscriptions_v18.xlsx"
OUTPUT_FILE = os.path.join(SCRIPT_DIR, OUTPUT_FILENAME)


def get_arg_parser():
    parser = argparse.ArgumentParser(
        description="Verifica existencia de suscripciones desde Excel."
    )
    parser.add_argument(
        "--limit", type=int, help="Límite de registros a procesar", default=None
    )
    return parser


def get_v18_ids_batch(v13_ids: List[int], model_v13: str) -> Dict[int, int]:
    """
    Busca IDs de v18 en lote para una lista de IDs de v13.
    Retorna un diccionario {v13_id: v18_id}.
    """
    model_v18 = MODEL_MAP_V13_TO_V18.get(model_v13, model_v13)
    mapping = {}

    # Procesar en lotes de 1000
    chunk_size = 1000
    for i in range(0, len(v13_ids), chunk_size):
        chunk = v13_ids[i : i + chunk_size]
        domain = [("v13_id", "in", chunk), ("model_name", "=", model_v18)]
        results = odoo_v18.search_read(
            "migration.tracking", domain, ["v13_id", "v18_id"]
        )

        for res in results:
            mapping[res["v13_id"]] = res["v18_id"]

    return mapping


def check_existence_batch(v18_ids: List[int], model_v18: str) -> Dict[int, bool]:
    """
    Verifica la existencia de registros en v18 en lote.
    Retorna un diccionario {v18_id: bool}.
    """
    exists_map = {}

    # Procesar en lotes de 1000
    chunk_size = 1000
    for i in range(0, len(v18_ids), chunk_size):
        chunk = v18_ids[i : i + chunk_size]
        # Usamos search_read para obtener los IDs que existen
        existing_records = odoo_v18.search_read(
            model_v18, [("id", "in", chunk)], ["id"]
        )
        existing_ids = {r["id"] for r in existing_records}

        for vid in chunk:
            exists_map[vid] = vid in existing_ids

    return exists_map


def check_subscriptions():
    parser = get_arg_parser()
    args = parser.parse_args()

    print("=" * 70)
    print("VERIFICANDO SUSCRIPCIONES EN ODOO 18 (OPTIMIZADO)")
    print(f"Archivo entrada: {EXCEL_FILE}")
    print(f"Archivo salida: {OUTPUT_FILE}")
    if args.limit:
        print(f"Límite: {args.limit} registros")
    print("=" * 70)

    try:
        df = pd.read_excel(EXCEL_FILE)
    except FileNotFoundError:
        print(f"Error: No se encuentra el archivo {EXCEL_FILE}")
        return

    # Verificar columna ID
    if "ID" not in df.columns:
        print("Error: Falta la columna 'ID' en el Excel.")
        return

    # Filtrar filas sin ID
    df = df.dropna(subset=["ID"])

    total_file_records = len(df)
    if args.limit:
        df = df.iloc[: args.limit]

    records_to_process = len(df)
    print(f"Total registros en archivo: {total_file_records}")
    print(f"Registros a procesar: {records_to_process}")

    v13_ids = df["ID"].astype(int).tolist()

    print("\n1. Buscando IDs migrados en migration.tracking...")
    migration_map = get_v18_ids_batch(v13_ids, "contract.contract")
    print(f"   Encontrados {len(migration_map)} registros migrados.")

    v18_ids_found = list(migration_map.values())

    print("\n2. Verificando existencia real en sale.subscription...")
    existence_map = check_existence_batch(v18_ids_found, "sale.subscription")
    print(f"   Verificados {len(existence_map)} registros en sale.subscription.")

    results = []
    found_count = 0
    missing_count = 0  # No migrado
    deleted_count = 0  # Migrado pero borrado

    print("\nGenerando reporte...")

    for index, row in df.iterrows():
        try:
            v13_id = int(row["ID"])
            v18_id = migration_map.get(v13_id)

            status = "MISSING"

            if v18_id:
                if existence_map.get(v18_id):
                    status = "FOUND"
                    found_count += 1
                else:
                    status = "MIGRATED_BUT_DELETED"
                    deleted_count += 1
            else:
                missing_count += 1

            results.append(
                {
                    "v13_id": v13_id,
                    "v18_id": v18_id if v18_id and status != "MISSING" else None,
                    "status": status,
                    "original_row_index": index + 2,
                }
            )

        except Exception as e:
            results.append(
                {
                    "v13_id": row.get("ID"),
                    "v18_id": None,
                    "status": f"ERROR: {str(e)}",
                    "original_row_index": index + 2,
                }
            )

    # Crear DataFrame de resultados
    results_df = pd.DataFrame(results)

    # Guardar a Excel
    print(f"\nGuardando resultados en {OUTPUT_FILE}...")
    results_df.to_excel(OUTPUT_FILE, index=False)

    print("\n" + "=" * 70)
    print("RESUMEN FINAL")
    print("=" * 70)
    print(f"Total procesados: {records_to_process}")
    print(f"Encontrados correctamente en v18 (FOUND): {found_count}")
    print(f"No migrados (MISSING): {missing_count}")
    print(f"Migrados pero no existen en DB v18 (MIGRATED_BUT_DELETED): {deleted_count}")
    print("=" * 70)


if __name__ == "__main__":
    check_subscriptions()
