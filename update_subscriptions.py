"""
Script para actualizar sale.subscription (v18) desde un archivo Excel.
Actualiza:
- partner_id (Cliente)
- distributor_id (Distribuidor Principal)
- invoice_recipient_id (Contacto de facturación)

Uso:
    python3 migration/update_subscriptions.py [--limit N] [--start-index N]

Argumentos:
    --limit N: Procesa solo los primeros N registros del Excel (útil para pruebas).
    --start-index N: Comienza a procesar desde la fila N (útil para retomar tras errores).
"""

import sys
import os
import argparse
import pandas as pd

# Add parent directory to path to allow running from migration/ directory
sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from connections import odoo_v18, odoo_v13
from migration_utils import get_v18_id, get_v18_record

# Configuración
# Resolve path relative to script location
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
EXCEL_FILENAME = "contract.contract-rels20260210 modificado última versión.xlsx"
# EXCEL_FILENAME = "Libro1.xlsx"
EXCEL_FILE = os.path.join(SCRIPT_DIR, EXCEL_FILENAME)
BATCH_SIZE = 100


def get_arg_parser():
    parser = argparse.ArgumentParser(description="Actualiza suscripciones desde Excel.")
    parser.add_argument(
        "--limit", type=int, help="Límite de registros a procesar", default=None
    )
    parser.add_argument(
        "--start-index",
        type=int,
        help="Índice de inicio (0-based) o número de registro (1-based)",
        default=0,
    )
    return parser


def update_subscriptions():
    parser = get_arg_parser()
    args = parser.parse_args()

    print("=" * 70)
    print("ACTUALIZANDO sale.subscription DESDE EXCEL")
    print(f"Archivo: {EXCEL_FILE}")
    if args.limit:
        print(f"Límite: {args.limit} registros")
    if args.start_index:
        print(f"Iniciando desde registro: {args.start_index}")
    print("=" * 70)

    try:
        df = pd.read_excel(EXCEL_FILE)
    except FileNotFoundError:
        print(f"Error: No se encuentra el archivo {EXCEL_FILE}")
        return

    # Verificar columnas requeridas
    required_columns = {
        "ID": "ID Contrato (v13)",
        "Cliente/ID": "Partner ID (v13)",
        "Distribuidor Principal/ID": "Distributor ID (v13)",
        "Contacto de facturación/ID": "Invoice Recipient ID (v13)",
    }

    missing_cols = [col for col in required_columns if col not in df.columns]
    if missing_cols:
        print(f"Error: Faltan columnas en el Excel: {missing_cols}")
        return

    # Filtrar filas sin ID
    df = df.dropna(subset=["ID"])

    # Aplicar límite si se solicita
    # Slice df based on start_index and limit.
    # args.start_index is treated as 1-based index for user convenience in this context

    total_file_records = len(df)  # Total records in original file

    start = args.start_index - 1 if args.start_index > 0 else 0
    if start < 0:
        start = 0

    if args.limit:
        df = df.iloc[start : start + args.limit]
    else:
        df = df.iloc[start:]

    records_to_process = len(df)
    print(f"Total registros en archivo: {total_file_records}")
    print(f"Registros a procesar en esta ejecución: {records_to_process}")

    updated_count = 0
    skipped_count = 0
    error_count = 0

    # Verificar existencia de campos en v18
    print("\nVerificando campos en sale.subscription...")
    fields_to_check = ["partner_id", "distributor_id", "invoice_recipient_id"]
    available_fields = odoo_v18.fields_get("sale.subscription", fields_to_check)
    missing_model_fields = [f for f in fields_to_check if f not in available_fields]

    if missing_model_fields:
        print(
            f"ADVERTENCIA: Los siguientes campos no existen en sale.subscription: {missing_model_fields}"
        )
        response = input("¿Desea continuar ignorando estos campos? (s/n): ")
        if response.lower() != "s":
            return
        # Remover campos faltantes de la lista a actualizar
        fields_to_check = [f for f in fields_to_check if f in available_fields]

    print(f"Campos a actualizar: {fields_to_check}")
    print("-" * 70)

    for index, row in df.iterrows():
        try:
            v13_contract_id = int(row["ID"])

            # Obtener ID de v18 para el contrato
            v18_contract_id = get_v18_id(v13_contract_id, "sale.subscription")

            if not v18_contract_id:
                print(
                    f"[{index + 1}/{total_file_records}] Skip: Contrato v13 {v13_contract_id} no migrado."
                )
                skipped_count += 1
                continue

            vals = {}
            v18_distributor_id = None
            v13_distributor_id = None

            # 2. Distributor (Procesar antes para tener el ID para el Partner)
            if pd.notna(row["Distribuidor Principal/ID"]):
                v13_distributor_id = int(row["Distribuidor Principal/ID"])
                v18_distributor_id = get_v18_id(v13_distributor_id, "res.partner")

                if "distributor_id" in fields_to_check:
                    if v18_distributor_id:
                        vals["distributor_id"] = v18_distributor_id
                    else:
                        print(
                            f"  Advertencia: Distribuidor v13 {v13_distributor_id} no encontrado en v18."
                        )

            # 1. Partner (Cliente)
            if pd.notna(row["Cliente/ID"]):
                v13_partner_id = int(row["Cliente/ID"])
                v18_partner_id = get_v18_id(v13_partner_id, "res.partner")

                if "partner_id" in fields_to_check:
                    if v18_partner_id:
                        vals["partner_id"] = v18_partner_id
                    else:
                        print(
                            f"  Advertencia: Cliente v13 {v13_partner_id} no encontrado en v18."
                        )

                # ACTUALIZAR PARTNER: Asignar distributor_id al cliente
                if v18_partner_id and v18_distributor_id:
                    try:
                        odoo_v18.write(
                            "res.partner",
                            [v18_partner_id],
                            {"distributor_id": v18_distributor_id},
                        )
                        print(
                            f"  > Partner {v18_partner_id} actualizado con distributor_id {v18_distributor_id}"
                        )
                    except Exception as e:
                        print(f"  Error actualizando Partner {v18_partner_id}: {e}")

            # 3. Invoice Recipient
            if "invoice_recipient_id" in fields_to_check and pd.notna(
                row["Contacto de facturación/ID"]
            ):
                v13_invoice_recipient_id = int(row["Contacto de facturación/ID"])
                v18_invoice_recipient_id = get_v18_id(
                    v13_invoice_recipient_id, "res.partner"
                )
                if v18_invoice_recipient_id:
                    vals["invoice_recipient_id"] = v18_invoice_recipient_id
                else:
                    print(
                        f"  Advertencia: Contacto facturación v13 {v13_invoice_recipient_id} no encontrado en v18."
                    )

            # 4. Comision (Desde Distribuidor v13)
            # Se busca la comision en el Distribuidor de v13 y se asigna/crea en v18
            if v13_distributor_id:
                try:
                    distributor_data = odoo_v13.read(
                        "res.partner", [v13_distributor_id], ["comision"]
                    )

                    if distributor_data:
                        # Obtener comision (puede ser 0)
                        comision = distributor_data[0].get("comision", 0)

                        # Buscar o crear commission.percentage en v18
                        commission_p = odoo_v18.search_read(
                            "commission.percentage",
                            [("percentage", "=", comision)],
                            ["id"],
                        )

                        commission_id = False
                        if commission_p:
                            commission_id = commission_p[0]["id"]
                        elif comision != 0:
                            # Crear nueva comision
                            new_comm = odoo_v18.create(
                                "commission.percentage",
                                {
                                    "percentage": comision,
                                    "name": f"Comision {comision}%",
                                },
                            )
                            # create returns ID directly or a dict/list depending on version/client?
                            # Usually returns ID. Let's assume ID. update_distributor uses return value directly?
                            # update_distributor: commission_percentage = odoo_v18.create(...)
                            # It expects a dict or object. Let's check update_distributor return.
                            # actually odoo_client.create returns the ID.
                            commission_id = new_comm

                        if commission_id and comision != 0:
                            vals["commission_percentage_id"] = commission_id
                            print(
                                f"  > Comision {comision}% asignada (ID: {commission_id})"
                            )
                        elif comision == 0:
                            print(f"  > Comision 0%.")

                except Exception as e:
                    print(
                        f"  Error procesando comision para distribuidor {v13_distributor_id}: {e}"
                    )

            if vals:
                odoo_v18.write("sale.subscription", [v18_contract_id], vals)
                print(
                    f"[{index + 1}/{total_file_records}] OK: Contrato v18 {v18_contract_id} actualizado. Vals: {vals}"
                )
                updated_count += 1
            else:
                print(
                    f"[{index + 1}/{total_file_records}] Skip: Sin datos para actualizar para contrato {v18_contract_id}."
                )
                skipped_count += 1

        except Exception as e:
            print(
                f"[{index + 1}/{total_file_records}] Error procesando fila {index}: {e}"
            )
            error_count += 1

    print("\n" + "=" * 70)
    print("RESUMEN FINAL")
    print("=" * 70)
    print(f"Total procesados: {updated_count}")
    print(f"Saltados: {skipped_count}")
    print(f"Errores: {error_count}")


if __name__ == "__main__":
    update_subscriptions()
