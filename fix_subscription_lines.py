"""
Script para corregir datos monetarios en sale.subscription.line (v18).

Usa migration.tracking para encontrar la línea original de contract.line (v13),
obtiene price_unit, quantity y discount de v13, y los coloca en la línea v18.

Uso:
    python3 fix_subscription_lines.py [--dry-run] [--limit N] [--offset N] [--contract-id ID]
"""

import sys
import os
import argparse

sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from connections import odoo_v13, odoo_v18

# ─── Configuración ──────────────────────────────────────────────────────────
BATCH_SIZE = 100
LINE_MODEL = "sale.subscription.line"
TRACKING_MODEL = "migration.tracking"
V13_LINE_MODEL = "contract.line"
# Campos a leer de la línea v18
V18_LINE_FIELDS = [
    "id",
    "product_uom_qty",
    "price_unit",
    "discount",
    "sale_subscription_id",
]

# Campos a leer de la línea v13
V13_LINE_FIELDS = [
    "id",
    "quantity",
    "price_unit",
    "discount",
]


def get_arg_parser():
    parser = argparse.ArgumentParser(
        description="Corrige datos monetarios (precio, cantidad, descuento) en sale.subscription.line"
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Solo muestra lo que se haría, sin modificar datos.",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Límite de líneas a procesar.",
    )
    parser.add_argument(
        "--offset",
        type=int,
        default=0,
        help="Offset para paginación (saltar N líneas).",
    )
    parser.add_argument(
        "--contract-id",
        type=int,
        default=None,
        help="ID de contract.contract en v13 para procesar solo sus líneas.",
    )
    return parser


def fix_subscription_lines():
    parser = get_arg_parser()
    args = parser.parse_args()

    dry_run = args.dry_run
    limit = args.limit
    offset = args.offset
    contract_id = args.contract_id

    print("=" * 70)
    print("CORRIGIENDO DATOS MONETARIOS EN sale.subscription.line")
    if dry_run:
        print(">>> MODO DRY-RUN: No se modificará nada <<<")
    if contract_id:
        print(f"Contrato v13: {contract_id}")
    if limit:
        print(f"Límite: {limit} líneas")
    if offset:
        print(f"Offset: {offset}")
    print("=" * 70)

    # ── Si se pasa --contract-id, buscar la suscripción v18 correspondiente
    v18_subscription_id = None
    if contract_id:
        print(f"\nBuscando suscripción v18 para contract.contract {contract_id}...")
        sub_tracking = odoo_v18.search_read(
            TRACKING_MODEL,
            [
                ("model_name", "=", "sale.subscription"),
                ("v13_id", "=", contract_id),
            ],
            fields=["v18_id"],
            limit=1,
        )
        if not sub_tracking:
            print(f"  ❌ No se encontró tracking para contract.contract {contract_id}")
            return
        v18_subscription_id = sub_tracking[0]["v18_id"]
        print(f"  Suscripción v18: {v18_subscription_id}")

    # ── Paso 1: Obtener líneas y tracking ───────────────────────────────
    if v18_subscription_id:
        # Ruta rápida: solo las líneas de la suscripción específica
        print(f"\n[1/3] Obteniendo líneas de suscripción {v18_subscription_id}...")
        v18_line_ids = odoo_v18.search(
            LINE_MODEL,
            [("sale_subscription_id", "=", v18_subscription_id)],
        )
        print(f"  Líneas encontradas: {len(v18_line_ids)}")

        # Buscar tracking solo para esas líneas
        print("\n[2/3] Obteniendo tracking de esas líneas...")
        v18_to_v13_map = {}
        for lid in v18_line_ids:
            tracking = odoo_v18.search_read(
                TRACKING_MODEL,
                [
                    ("model_name", "=", LINE_MODEL),
                    ("v18_id", "=", lid),
                ],
                fields=["v13_id", "v18_id"],
                limit=1,
            )
            if tracking:
                v18_to_v13_map[tracking[0]["v18_id"]] = tracking[0]["v13_id"]
        print(f"  Tracking encontrados: {len(v18_to_v13_map)}")
        tracking_count = len(v18_to_v13_map)
    else:
        # Ruta completa: todas las líneas de tracking
        print("\n[1/3] Obteniendo líneas de tracking (migration.tracking)...")
        tracking_domain = [("model_name", "=", LINE_MODEL)]
        tracking_count = odoo_v18.search_count(TRACKING_MODEL, tracking_domain)
        print(f"  Total líneas en migration.tracking: {tracking_count}")

        all_tracking = []
        for batch_offset in range(0, tracking_count, BATCH_SIZE):
            batch = odoo_v18.search_read(
                TRACKING_MODEL,
                tracking_domain,
                fields=["v13_id", "v18_id"],
                offset=batch_offset,
                limit=BATCH_SIZE,
            )
            all_tracking.extend(batch)

        print(f"  Tracking cargados: {len(all_tracking)}")
        v18_to_v13_map = {t["v18_id"]: t["v13_id"] for t in all_tracking}
        v18_line_ids = list(v18_to_v13_map.keys())

    # ── Obtener líneas de suscripción en v18 ────────────────────────────
    print(
        "\n[2/3] Obteniendo líneas de suscripción en v18..."
        if not v18_subscription_id
        else ""
    )

    # Aplicar offset y limit
    if offset:
        v18_line_ids = v18_line_ids[offset:]
    if limit:
        v18_line_ids = v18_line_ids[:limit]

    total_to_process = len(v18_line_ids)
    print(f"  Líneas a procesar: {total_to_process}")

    # Leer líneas v18 en lotes
    all_v18_lines = []
    for batch_offset in range(0, len(v18_line_ids), BATCH_SIZE):
        batch_ids = v18_line_ids[batch_offset : batch_offset + BATCH_SIZE]
        batch_data = odoo_v18.read(LINE_MODEL, batch_ids, V18_LINE_FIELDS)
        all_v18_lines.extend(batch_data)

    # ── Paso 3: Leer datos monetarios de v13 y aplicar ──────────────────
    print(
        f"\n[3/3] {'Simulando' if dry_run else 'Aplicando'} correcciones monetarias..."
    )

    updated = 0
    errors = 0
    skipped_no_v13 = 0
    skipped_same = 0

    for idx, v18_line in enumerate(all_v18_lines):
        v18_line_id = v18_line["id"]
        v13_line_id = v18_to_v13_map.get(v18_line_id)

        if not v13_line_id:
            skipped_no_v13 += 1
            continue

        # Obtener datos monetarios de v13
        try:
            v13_line_data = odoo_v13.read(
                V13_LINE_MODEL, [v13_line_id], V13_LINE_FIELDS
            )
        except Exception as e:
            print(f"  Error leyendo línea v13 {v13_line_id}: {e}")
            errors += 1
            continue

        if not v13_line_data:
            print(f"  Línea v13 {v13_line_id} no encontrada")
            skipped_no_v13 += 1
            continue

        v13_line = v13_line_data[0]

        # Valores de v13
        v13_price_unit = v13_line.get("price_unit", 0)
        v13_quantity = v13_line.get("quantity", 1)
        v13_discount = v13_line.get("discount", 0)

        # Valores actuales en v18
        v18_price_unit = v18_line.get("price_unit", 0)
        v18_quantity = v18_line.get("product_uom_qty", 1)
        v18_discount = v18_line.get("discount", 0)

        # Si ya coinciden, no actualizar
        # if (
        #     v13_price_unit == v18_price_unit
        #     and v13_quantity == v18_quantity
        #     and v13_discount == v18_discount
        # ):
        #     skipped_same += 1
        #     continue

        vals = {
            "price_unit": v13_price_unit,
            "product_uom_qty": v13_quantity,
            "discount": v13_discount,
        }

        subscription_name = (
            v18_line["sale_subscription_id"][1]
            if v18_line.get("sale_subscription_id")
            else "?"
        )

        if dry_run:
            print(
                f"  [{idx + 1}/{total_to_process}] 🔍 Línea {v18_line_id} "
                f"(Suscripción: {subscription_name}): "
                f"price_unit: {v18_price_unit} → {v13_price_unit}, "
                f"qty: {v18_quantity} → {v13_quantity}, "
                f"discount: {v18_discount} → {v13_discount}"
            )
            updated += 1
        else:
            try:
                odoo_v18.write(LINE_MODEL, [v18_line_id], vals)
                print(
                    f"  [{idx + 1}/{total_to_process}] ✅ Línea {v18_line_id} "
                    f"(Suscripción: {subscription_name}): "
                    f"price_unit: {v18_price_unit} → {v13_price_unit}, "
                    f"qty: {v18_quantity} → {v13_quantity}, "
                    f"discount: {v18_discount} → {v13_discount}"
                )
                updated += 1
            except Exception as e:
                print(
                    f"  [{idx + 1}/{total_to_process}] ❌ Error en línea {v18_line_id}: {e}"
                )
                errors += 1

        # Log de progreso cada 100 líneas
        if (idx + 1) % 100 == 0 or (idx + 1) == total_to_process:
            print(
                f"  Progreso: {idx + 1}/{total_to_process} procesadas, {updated} actualizadas"
            )

    # ── Resumen ─────────────────────────────────────────────────────────
    print("\n" + "=" * 70)
    print("RESUMEN FINAL")
    print("=" * 70)
    print(f"Total líneas tracking:       {tracking_count}")
    print(f"Líneas procesadas:           {total_to_process}")
    print(f"Sin línea v13 (skip):        {skipped_no_v13}")
    print(f"Ya coinciden (skip):         {skipped_same}")
    print(f"{'Actualizaciones simuladas' if dry_run else 'Actualizadas'}:  {updated}")
    print(f"Errores:                     {errors}")

    if dry_run and updated > 0:
        print("\n>>> Ejecuta sin --dry-run para aplicar los cambios <<<")


if __name__ == "__main__":
    fix_subscription_lines()
