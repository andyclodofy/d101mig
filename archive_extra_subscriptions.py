"""
Script para archivar las suscripciones extra en Odoo 18.
Lee el archivo 'extra_subscriptions_v18.xlsx' y establece active=False
para cada suscripción listada.

Uso:
    python3 archive_extra_subscriptions.py
"""

import sys
import os
import pandas as pd
from typing import List

# Add parent directory to path
sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), ".")))

from connections import odoo_v18

# Configuración
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
INPUT_FILENAME = "extra_subscriptions_v18.xlsx"
INPUT_FILE = os.path.join(SCRIPT_DIR, INPUT_FILENAME)
BATCH_SIZE = 100


def archive_subscriptions():
    print("=" * 70)
    print("ARCHIVANDO SUSCRIPCIONES EXTRA EN ODOO 18")
    print(f"Archivo entrada: {INPUT_FILE}")
    print("=" * 70)

    try:
        df = pd.read_excel(INPUT_FILE)
    except FileNotFoundError:
        print(f"Error: No se encuentra el archivo {INPUT_FILE}")
        return

    if "v18_id" not in df.columns:
        print("Error: Falta columna 'v18_id' en Excel")
        return

    # Obtener IDs a archivar
    ids_to_archive = df["v18_id"].dropna().astype(int).tolist()
    total_records = len(ids_to_archive)

    print(f"Total suscripciones a archivar: {total_records}")

    if total_records == 0:
        print("Nada que archivar.")
        return

    confirm = input(
        f"¿Está seguro de que desea archivar {total_records} suscripciones? (escriba 'SI' para confirmar): "
    )
    if confirm != "SI":
        print("Cancelado.")
        return

    print("\nProcesando...")

    archived_count = 0
    error_count = 0

    # Procesar en lotes
    for i in range(0, total_records, BATCH_SIZE):
        batch_ids = ids_to_archive[i : i + BATCH_SIZE]
        try:
            # Archivar lote
            odoo_v18.write("sale.subscription", batch_ids, {"active": False})

            # Verificar (opcional, pero buena práctica)
            # Ojo: search por defecto solo busca active=True, asi que si no los encuentra es buena señal
            # Para verificar que están archivados, tendríamos que buscar con active_test=False en el contexto
            # o buscar explícitamente active=False.
            # Por simplicidad asumimos que si write no falló, se actualizaron.

            archived_count += len(batch_ids)
            print(
                f"Archivados: {min(i + BATCH_SIZE, total_records)}/{total_records}",
                end="\r",
            )

        except Exception as e:
            print(f"\nError archivando lote {i}-{i + BATCH_SIZE}: {e}")
            # Intentar uno por uno si falla el lote?
            print("  Intentando uno por uno para este lote...")
            for single_id in batch_ids:
                try:
                    odoo_v18.write("sale.subscription", [single_id], {"active": False})
                    archived_count += 1
                except Exception as e2:
                    print(f"  Error ID {single_id}: {e2}")
                    error_count += 1

    print("\n" + "=" * 70)
    print("RESUMEN FINAL")
    print("=" * 70)
    print(f"Total procesados: {total_records}")
    print(f"Archivados correctamente: {archived_count}")
    print(f"Errores: {error_count}")
    print("=" * 70)


if __name__ == "__main__":
    archive_subscriptions()
