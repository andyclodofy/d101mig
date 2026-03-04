"""
Script para crear migration.tracking para líneas de sale.subscription.line
que NO tienen tracking, usando el producto (x_v13_id) para encontrar la
línea correspondiente en contract.line de v13.

Estrategia:
  1. Encontrar líneas v18 sin tracking (v18_id no existe en tracking)
  2. Obtener el product_id de la línea → x_v13_id del producto
  3. Buscar la suscripción v18 → contrato v13 via tracking
  4. En el contrato v13, buscar la contract.line con ese product_id v13
  5. Crear el tracking: v18_id → v13_id

Uso:
    python3 create_missing_tracking.py [--dry-run] [--limit N]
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


def get_all_tracked_v18_ids():
    """Obtener todos los v18_id que YA tienen tracking (sin duplicados)."""
    tracked = set()
    total = odoo_v18.search_count(TRACKING_MODEL, [("model_name", "=", LINE_MODEL)])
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


def get_product_v13_map(product_ids):
    """Dado un listado de product.product IDs (v18), devolver {v18_prod_id: v13_prod_id}."""
    result = {}
    pid_list = list(product_ids)
    for off in range(0, len(pid_list), BATCH_SIZE):
        batch = pid_list[off : off + BATCH_SIZE]
        data = odoo_v18.read("product.product", batch, ["id", "x_v13_id"])
        for p in data:
            if p.get("x_v13_id"):
                result[p["id"]] = p["x_v13_id"]
    return result


def main():
    parser = argparse.ArgumentParser(
        description="Crea migration.tracking para líneas sin mapeo, usando x_v13_id del producto"
    )
    parser.add_argument("--dry-run", action="store_true", help="No crear tracking.")
    parser.add_argument("--limit", type=int, default=None, help="Límite de líneas.")
    args = parser.parse_args()
    dry_run = args.dry_run

    print("=" * 70)
    print("CREAR TRACKING FALTANTE VÍA PRODUCTO x_v13_id")
    if dry_run:
        print(">>> MODO DRY-RUN <<<")
    print("=" * 70)

    # ── 1. Encontrar líneas sin tracking ────────────────────────────────
    print("\n[1/5] Encontrando líneas sin tracking...")
    all_v18_ids = set(odoo_v18.search(LINE_MODEL, []))
    tracked_v18_ids = get_all_tracked_v18_ids()
    unmapped_ids = sorted(all_v18_ids - tracked_v18_ids)
    print(f"  Total líneas v18:       {len(all_v18_ids)}")
    print(f"  Con tracking (único):   {len(tracked_v18_ids)}")
    print(f"  Sin tracking:           {len(unmapped_ids)}")

    if not unmapped_ids:
        print("\n  ✅ Todas las líneas tienen tracking.")
        return

    # ── 2. Leer datos de líneas sin tracking ────────────────────────────
    print("\n[2/5] Leyendo datos de líneas sin tracking...")
    unmapped_lines = []
    ids_to_read = unmapped_ids[: args.limit] if args.limit else unmapped_ids
    for off in range(0, len(ids_to_read), BATCH_SIZE):
        batch = ids_to_read[off : off + BATCH_SIZE]
        data = odoo_v18.read(
            LINE_MODEL,
            batch,
            [
                "id",
                "product_id",
                "sale_subscription_id",
                "price_unit",
                "product_uom_qty",
                "discount",
            ],
        )
        unmapped_lines.extend(data)

    # Filtrar solo V13/SUB
    v13_sub_lines = [
        l
        for l in unmapped_lines
        if l.get("sale_subscription_id") and "V13/SUB" in l["sale_subscription_id"][1]
    ]
    other_lines = len(unmapped_lines) - len(v13_sub_lines)
    print(f"  Líneas V13/SUB (a mapear): {len(v13_sub_lines)}")
    print(f"  Otras (excluidas):         {other_lines}")

    if not v13_sub_lines:
        print("\n  No hay líneas V13/SUB sin tracking.")
        return

    # ── 3. Mapear productos v18 → v13 ──────────────────────────────────
    print("\n[3/5] Mapeando productos v18 → v13 via x_v13_id...")
    product_ids = set()
    for l in v13_sub_lines:
        if l.get("product_id"):
            product_ids.add(l["product_id"][0])
    prod_v18_to_v13 = get_product_v13_map(product_ids)
    print(f"  Productos con x_v13_id: {len(prod_v18_to_v13)}/{len(product_ids)}")

    # ── 4. Buscar contratos v13 y emparejar ─────────────────────────────
    print("\n[4/5] Emparejando por producto...")

    # Agrupar por suscripción
    sub_groups = {}
    for l in v13_sub_lines:
        sub_id = l["sale_subscription_id"][0]
        sub_name = l["sale_subscription_id"][1]
        sub_groups.setdefault(sub_id, {"name": sub_name, "lines": []})
        sub_groups[sub_id]["lines"].append(l)

    # Precargar contratos v13 de todas las suscripciones
    print(f"  Suscripciones a buscar: {len(sub_groups)}")
    sub_to_contract = {}
    for sub_id in sub_groups:
        t = odoo_v18.search_read(
            TRACKING_MODEL,
            [("model_name", "=", "sale.subscription"), ("v18_id", "=", sub_id)],
            fields=["v13_id"],
            limit=1,
        )
        if t:
            sub_to_contract[sub_id] = t[0]["v13_id"]

    print(f"  Con contrato v13: {len(sub_to_contract)}/{len(sub_groups)}")

    # Cache de líneas v13 por contrato
    contract_lines_cache = {}

    to_create = []
    matched = 0
    unmatched_no_product = 0
    unmatched_no_contract = 0
    unmatched_no_v13_line = 0
    matched_exact = 0
    matched_product_only = 0

    for sub_id, group in sub_groups.items():
        v13_contract_id = sub_to_contract.get(sub_id)
        if not v13_contract_id:
            unmatched_no_contract += len(group["lines"])
            continue

        # Obtener líneas v13 del contrato (con cache)
        if v13_contract_id not in contract_lines_cache:
            v13_ids = odoo_v13.search(
                V13_LINE_MODEL, [("contract_id", "=", v13_contract_id)]
            )
            if v13_ids:
                v13_data = odoo_v13.read(
                    V13_LINE_MODEL,
                    v13_ids,
                    ["id", "product_id", "quantity", "price_unit", "discount"],
                )
            else:
                v13_data = []
            contract_lines_cache[v13_contract_id] = v13_data

        v13_lines = contract_lines_cache[v13_contract_id]

        # Crear mapa de product_id → líneas v13
        # Permitimos múltiples líneas con el mismo producto
        v13_by_product = {}
        for cl in v13_lines:
            if cl.get("product_id"):
                pid = cl["product_id"][0]
                v13_by_product.setdefault(pid, []).append(cl)

        for v18_line in group["lines"]:
            v18_prod_id = (
                v18_line["product_id"][0] if v18_line.get("product_id") else None
            )

            if not v18_prod_id:
                unmatched_no_product += 1
                continue

            v13_prod_id = prod_v18_to_v13.get(v18_prod_id)
            if not v13_prod_id:
                unmatched_no_product += 1
                continue

            candidates = v13_by_product.get(v13_prod_id, [])
            if not candidates:
                unmatched_no_v13_line += 1
                continue

            # Intentar match exacto por precio + cantidad + descuento
            best = None
            for c in candidates:
                if (
                    c.get("price_unit") == v18_line.get("price_unit")
                    and c.get("quantity") == v18_line.get("product_uom_qty")
                    and c.get("discount") == v18_line.get("discount")
                ):
                    best = c
                    matched_exact += 1
                    break

            if not best:
                # Match por producto solamente, tomar el primero
                best = candidates[0]
                matched_product_only += 1

            to_create.append(
                {
                    "v18_line_id": v18_line["id"],
                    "v13_line_id": best["id"],
                    "sub_name": group["name"],
                }
            )
            matched += 1

    # ── 5. Crear tracking ───────────────────────────────────────────────
    print(f"\n{'=' * 70}")
    print(f"[5/5] {'Simulando' if dry_run else 'Creando'} tracking")
    print(f"{'=' * 70}")
    print(f"  Matched total:         {matched}")
    print(f"    - Exact:             {matched_exact}")
    print(f"    - Solo producto:     {matched_product_only}")
    print(f"  Sin producto/x_v13:    {unmatched_no_product}")
    print(f"  Sin contrato v13:      {unmatched_no_contract}")
    print(f"  Sin línea v13:         {unmatched_no_v13_line}")

    created = 0
    errors = 0
    for item in to_create:
        if dry_run:
            print(
                f"  🔍 v18={item['v18_line_id']} → v13={item['v13_line_id']} "
                f"({item['sub_name']})"
            )
            created += 1
        else:
            try:
                odoo_v18.create(
                    TRACKING_MODEL,
                    {
                        "model_name": LINE_MODEL,
                        "v18_id": item["v18_line_id"],
                        "v13_id": item["v13_line_id"],
                    },
                )
                created += 1
                if created % 50 == 0:
                    print(f"  Progreso: {created}/{len(to_create)}")
            except Exception as e:
                print(f"  ❌ Error v18={item['v18_line_id']}: {e}")
                errors += 1

    print(f"\n{'=' * 70}")
    print("RESUMEN")
    print(f"{'=' * 70}")
    print(f"  Líneas procesadas:     {len(v13_sub_lines)}")
    print(f"  Tracking {'simulados' if dry_run else 'creados'}:     {created}")
    if errors:
        print(f"  Errores:               {errors}")

    if dry_run and created > 0:
        print("\n>>> Ejecuta sin --dry-run para crear los tracking <<<")


if __name__ == "__main__":
    main()
