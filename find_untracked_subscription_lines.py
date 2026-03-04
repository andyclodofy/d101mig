"""
Script para migrar migration.tracking faltantes de sale.subscription.line.

Estrategia:
  1. Obtener v18_ids que YA tienen tracking en sale.subscription.line
  2. Obtener las líneas sin tracking, filtrando:
     - Que el producto tenga x_v13_id
     - Que la suscripción tenga tracking en sale.subscription
  3. Por cada línea válida, buscar en v13 la contract.line con el mismo
     producto (x_v13_id) dentro del contrato correspondiente
  4. Crear el migration.tracking: v18_id → v13_id

Uso:
    python3 find_untracked_subscription_lines.py [--dry-run] [--limit N]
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
SUB_MODEL = "sale.subscription"


def get_all_tracked_v18_ids():
    """Obtener todos los v18_id que YA tienen tracking para sale.subscription.line."""
    tracked = set()
    total = odoo_v18.search_count(TRACKING_MODEL, [("model_name", "=", LINE_MODEL)])
    print(f"  Registros en migration.tracking para '{LINE_MODEL}': {total}")
    for off in range(0, total, BATCH_SIZE):
        batch = odoo_v18.search_read(
            TRACKING_MODEL,
            [("model_name", "=", LINE_MODEL)],
            fields=["v18_id"],
            offset=off,
            limit=BATCH_SIZE,
        )
        tracked.update(t["v18_id"] for t in batch)
    return tracked


def get_tracked_subscriptions():
    """Obtener mapa {v18_sub_id: v13_contract_id} de suscripciones con tracking."""
    sub_map = {}
    total = odoo_v18.search_count(TRACKING_MODEL, [("model_name", "=", SUB_MODEL)])
    print(f"  Suscripciones con tracking: {total}")
    for off in range(0, total, BATCH_SIZE):
        batch = odoo_v18.search_read(
            TRACKING_MODEL,
            [("model_name", "=", SUB_MODEL)],
            fields=["v18_id", "v13_id"],
            offset=off,
            limit=BATCH_SIZE,
        )
        for t in batch:
            sub_map[t["v18_id"]] = t["v13_id"]
    return sub_map


def get_untracked_lines(tracked_ids):
    """Obtener las sale.subscription.line cuyo id NO está en los trackeados."""
    domain = [("id", "not in", list(tracked_ids))]
    return odoo_v18.search_read(
        LINE_MODEL, domain, fields=["id", "sale_subscription_id", "product_id"]
    )


def get_product_x_v13_ids(product_ids):
    """Dado un listado de product.product IDs (v18), devolver {prod_id: x_v13_id}."""
    result = {}
    pid_list = list(product_ids)
    for off in range(0, len(pid_list), BATCH_SIZE):
        batch = pid_list[off : off + BATCH_SIZE]
        data = odoo_v18.read("product.product", batch, ["id", "x_v13_id"])
        for p in data:
            if p.get("x_v13_id"):
                result[p["id"]] = p["x_v13_id"]
    return result


def find_v13_contract_line(v13_contract_id, x_v13_product_id):
    """Buscar en v13 la contract.line con ese producto en ese contrato."""
    return odoo_v13.search_read(
        V13_LINE_MODEL,
        [
            ("contract_id", "=", v13_contract_id),
            ("product_id", "=", x_v13_product_id),
        ],
        fields=["id", "product_id", "quantity", "price_unit", "discount"],
    )


def main():
    parser = argparse.ArgumentParser(
        description="Migrar tracking faltantes de sale.subscription.line"
    )
    parser.add_argument("--dry-run", action="store_true", help="No crear tracking, solo mostrar.")
    parser.add_argument("--limit", type=int, default=None, help="Límite de líneas a procesar.")
    args = parser.parse_args()
    dry_run = args.dry_run

    print("=" * 70)
    print("MIGRAR TRACKING FALTANTES DE sale.subscription.line")
    if dry_run:
        print(">>> MODO DRY-RUN <<<")
    print("=" * 70)

    # ── 1. Líneas ya trackeadas ──────────────────────────────────────────
    print("\n[1/4] Consultando tracking existentes de líneas...")
    tracked_line_ids = get_all_tracked_v18_ids()

    # ── 2. Suscripciones con tracking ────────────────────────────────────
    print("\n[2/4] Consultando suscripciones con tracking...")
    sub_to_contract = get_tracked_subscriptions()
    tracked_sub_ids = set(sub_to_contract.keys())

    # ── 3. Líneas sin tracking ───────────────────────────────────────────
    print("\n[3/4] Consultando líneas sin tracking...")
    untracked_lines = get_untracked_lines(tracked_line_ids)
    print(f"  Total líneas sin tracking: {len(untracked_lines)}")

    # Obtener x_v13_id de los productos
    print("  Obteniendo x_v13_id de productos...")
    product_ids = set()
    for line in untracked_lines:
        if line.get("product_id"):
            product_ids.add(line["product_id"][0])
    prod_v13_map = get_product_x_v13_ids(product_ids) if product_ids else {}
    print(f"  Productos con x_v13_id: {len(prod_v13_map)}/{len(product_ids)}")

    # Filtrar: solo líneas con x_v13_id Y cuya suscripción tenga tracking
    valid_lines = []
    skipped_no_v13_prod = 0
    skipped_no_sub_tracking = 0
    skipped_no_sub = 0

    for line in untracked_lines:
        sub = line.get("sale_subscription_id")
        if not sub:
            skipped_no_sub += 1
            continue

        sub_id = sub[0]
        if sub_id not in tracked_sub_ids:
            skipped_no_sub_tracking += 1
            continue

        prod_id = line["product_id"][0] if line.get("product_id") else None
        x_v13_prod = prod_v13_map.get(prod_id) if prod_id else None
        if not x_v13_prod:
            skipped_no_v13_prod += 1
            continue

        line["_x_v13_product_id"] = x_v13_prod
        line["_v13_contract_id"] = sub_to_contract[sub_id]
        valid_lines.append(line)

    print(f"\n  Líneas válidas (procesables):    {len(valid_lines)}")
    print(f"  Omitidas - sin suscripción:      {skipped_no_sub}")
    print(f"  Omitidas - sub sin tracking:     {skipped_no_sub_tracking}")
    print(f"  Omitidas - prod sin x_v13_id:    {skipped_no_v13_prod}")

    if not valid_lines:
        print("\n  No hay líneas procesables.")
        return

    if args.limit:
        valid_lines = valid_lines[: args.limit]
        print(f"  Limitado a: {len(valid_lines)} líneas")

    # ── 4. Buscar en v13 y crear tracking ────────────────────────────────
    print(f"\n[4/4] {'Simulando' if dry_run else 'Creando'} tracking (en tiempo real)...")
    print(f"\n  {'#':<6} {'ID v18':<10} {'Suscripción v18':<35} {'x_v13_prod':<12} {'Contrato v13':<14} {'contract.line v13'}")
    print(f"  {'-'*6} {'-'*10} {'-'*35} {'-'*12} {'-'*14} {'-'*30}")

    found = 0
    not_found_line = 0
    created = 0
    errors = 0
    total = len(valid_lines)

    for idx, line in enumerate(valid_lines, 1):
        line_id = line["id"]
        sub = line["sale_subscription_id"]
        sub_str = f"{sub[0]} - {sub[1]}"
        x_v13_prod = line["_x_v13_product_id"]
        v13_contract_id = line["_v13_contract_id"]

        v13_lines = find_v13_contract_line(v13_contract_id, x_v13_prod)

        if not v13_lines:
            print(
                f"  {idx}/{total} {line_id:<10} {sub_str:<35} {x_v13_prod:<12} {v13_contract_id:<14} ❌ No encontrada",
                flush=True,
            )
            not_found_line += 1
            continue

        v13_line = v13_lines[0]
        v13_line_id = v13_line["id"]
        found += 1

        if dry_run:
            print(
                f"  {idx}/{total} {line_id:<10} {sub_str:<35} {x_v13_prod:<12} {v13_contract_id:<14} ✅ v13_line={v13_line_id}",
                flush=True,
            )
            created += 1
        else:
            try:
                odoo_v18.create(
                    TRACKING_MODEL,
                    {
                        "model_name": LINE_MODEL,
                        "v18_id": line_id,
                        "v13_id": v13_line_id,
                    },
                )
                print(
                    f"  {idx}/{total} {line_id:<10} {sub_str:<35} {x_v13_prod:<12} {v13_contract_id:<14} ✅ v13_line={v13_line_id} [CREADO]",
                    flush=True,
                )
                created += 1
            except Exception as e:
                print(
                    f"  {idx}/{total} {line_id:<10} {sub_str:<35} {x_v13_prod:<12} {v13_contract_id:<14} ❌ Error: {e}",
                    flush=True,
                )
                errors += 1

    print(f"\n{'=' * 70}")
    print("RESUMEN")
    print(f"{'=' * 70}")
    print(f"  Líneas procesadas:         {total}")
    print(f"  Con match en v13:          {found}")
    print(f"  Sin contract.line v13:     {not_found_line}")
    print(f"  Tracking {'simulados' if dry_run else 'creados'}:       {created}")
    if errors:
        print(f"  Errores:                   {errors}")

    if dry_run and created > 0:
        print("\n>>> Ejecuta sin --dry-run para crear los tracking <<<")


if __name__ == "__main__":
    main()
