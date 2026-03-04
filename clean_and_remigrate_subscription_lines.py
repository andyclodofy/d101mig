"""
Script para limpiar y re-migrar sale.subscription.line en v18.

Proceso:
  FASE 1 - Buscar en v18 las sale.subscription.line SIN migration.tracking
            y eliminarlas (no están migradas correctamente).
  FASE 2 - Buscar en v13 las contract.line que deberían estar en v18
            (su contrato tiene tracking) pero la línea NO tiene tracking.
            Re-migrarlas correctamente.

Reglas de migración:
  - Si la línea v13 NO tiene producto: migrar solo name (etiqueta),
    price_unit, quantity y discount.
  - Si la línea v13 tiene producto: buscar equivalencia en v18 via
    product.product.x_v13_id.

Uso:
    python3 clean_and_remigrate_subscription_lines.py [--dry-run] [--limit N]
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


def get_line_tracking():
    """Una sola consulta: obtener v18_id y v13_id de todas las líneas trackeadas."""
    tracked_v18 = set()
    tracked_v13 = set()
    total = odoo_v18.search_count(TRACKING_MODEL, [("model_name", "=", LINE_MODEL)])
    print(f"  Registros en migration.tracking para '{LINE_MODEL}': {total}")
    for off in range(0, total, BATCH_SIZE):
        batch = odoo_v18.search_read(
            TRACKING_MODEL,
            [("model_name", "=", LINE_MODEL)],
            fields=["v18_id", "v13_id"],
            offset=off,
            limit=BATCH_SIZE,
        )
        for t in batch:
            tracked_v18.add(t["v18_id"])
            tracked_v13.add(t["v13_id"])
    return tracked_v18, tracked_v13


def get_subscription_tracking():
    """Obtener mapas de tracking de suscripciones."""
    v18_to_v13 = {}
    v13_to_v18 = {}
    total = odoo_v18.search_count(TRACKING_MODEL, [("model_name", "=", SUB_MODEL)])
    for off in range(0, total, BATCH_SIZE):
        batch = odoo_v18.search_read(
            TRACKING_MODEL,
            [("model_name", "=", SUB_MODEL)],
            fields=["v18_id", "v13_id"],
            offset=off,
            limit=BATCH_SIZE,
        )
        for t in batch:
            v18_to_v13[t["v18_id"]] = t["v13_id"]
            v13_to_v18[t["v13_id"]] = t["v18_id"]
    return v18_to_v13, v13_to_v18


def batch_find_v18_products(v13_product_ids):
    """Buscar productos v18 en lote por x_v13_id. Retorna {v13_prod_id: {id, name}}."""
    if not v13_product_ids:
        return {}
    prod_map = {}
    unique_ids = list(set(v13_product_ids))
    for off in range(0, len(unique_ids), BATCH_SIZE):
        batch_ids = unique_ids[off : off + BATCH_SIZE]
        results = odoo_v18.search_read(
            "product.product",
            [("x_v13_id", "in", batch_ids)],
            fields=["id", "name", "x_v13_id"],
        )
        for p in results:
            prod_map[p["x_v13_id"]] = {"id": p["id"], "name": p["name"]}
    return prod_map


def main():
    parser = argparse.ArgumentParser(
        description="Limpiar líneas sin tracking y re-migrar desde v13"
    )
    parser.add_argument(
        "--dry-run", action="store_true",
        help="No eliminar ni crear, solo mostrar."
    )
    parser.add_argument(
        "--limit", type=int, default=None,
        help="Límite de líneas a procesar (sin límite por defecto)."
    )
    args = parser.parse_args()
    dry_run = args.dry_run
    limit = args.limit

    print("=" * 70)
    print("LIMPIAR Y RE-MIGRAR sale.subscription.line")
    if dry_run:
        print(">>> MODO DRY-RUN: No se eliminará ni creará nada <<<")
    if limit:
        print(f"Límite: {limit} líneas")
    else:
        print("Sin límite de líneas")
    print("=" * 70)

    # ══════════════════════════════════════════════════════════════════════
    # PASO PREVIO: Obtener datos de tracking (mínimas peticiones)
    # ══════════════════════════════════════════════════════════════════════
    print("\n[0.1] Obteniendo suscripciones con tracking...")
    v18_sub_to_v13, v13_to_v18_sub = get_subscription_tracking()
    print(f"  Suscripciones con tracking: {len(v18_sub_to_v13)}")

    print("\n[0.2] Obteniendo tracking de líneas (v18_id + v13_id en una consulta)...")
    tracked_v18_ids, tracked_v13_line_ids = get_line_tracking()
    print(f"  IDs v18 con tracking: {len(tracked_v18_ids)}")
    print(f"  IDs v13 con tracking: {len(tracked_v13_line_ids)}")

    # ══════════════════════════════════════════════════════════════════════
    # IDENTIFICAR: Líneas v13 sin tracking de contratos migrados
    # ══════════════════════════════════════════════════════════════════════
    print("\n" + "=" * 70)
    print("IDENTIFICACIÓN: Líneas v13 sin tracking (contratos migrados)")
    print("=" * 70)

    v13_contract_ids = list(v13_to_v18_sub.keys())
    print(f"  Contratos v13 a revisar: {len(v13_contract_ids)}")

    untracked_v13_lines = []
    for off in range(0, len(v13_contract_ids), BATCH_SIZE):
        batch_ids = v13_contract_ids[off : off + BATCH_SIZE]
        v13_lines = odoo_v13.search_read(
            V13_LINE_MODEL,
            [("contract_id", "in", batch_ids)],
            fields=[
                "id", "name", "product_id", "quantity",
                "price_unit", "discount", "contract_id",
            ],
        )
        for line in v13_lines:
            if line["id"] not in tracked_v13_line_ids:
                untracked_v13_lines.append(line)

    print(f"  Líneas v13 sin tracking (a migrar): {len(untracked_v13_lines)}")

    # Suscripciones v18 afectadas
    subs_needing_remigration = set()
    for line in untracked_v13_lines:
        contract_id = line["contract_id"][0] if line.get("contract_id") else None
        if contract_id:
            v18_sub = v13_to_v18_sub.get(contract_id)
            if v18_sub:
                subs_needing_remigration.add(v18_sub)
    print(f"  Suscripciones v18 afectadas: {len(subs_needing_remigration)}")

    # ══════════════════════════════════════════════════════════════════════
    # FASE 1: ELIMINAR líneas v18 sin tracking (solo suscripciones afectadas)
    # ══════════════════════════════════════════════════════════════════════
    print("\n" + "=" * 70)
    print("FASE 1: Eliminar líneas v18 sin tracking (solo suscripciones afectadas)")
    print("=" * 70)

    # Buscar líneas v18 directamente en las suscripciones afectadas
    print("\n[1.1] Buscando líneas v18 en suscripciones afectadas...")
    untracked_v18_lines_data = []
    sub_list = list(subs_needing_remigration)
    for off in range(0, len(sub_list), BATCH_SIZE):
        batch_subs = sub_list[off : off + BATCH_SIZE]
        # Una sola búsqueda con todos los campos necesarios
        lines = odoo_v18.search_read(
            LINE_MODEL,
            [("sale_subscription_id", "in", batch_subs)],
            fields=[
                "id", "name", "product_id", "price_unit",
                "product_uom_qty", "discount", "sale_subscription_id",
            ],
        )
        for line in lines:
            if line["id"] not in tracked_v18_ids:
                untracked_v18_lines_data.append(line)

    print(f"  Líneas v18 sin tracking en suscripciones afectadas: {len(untracked_v18_lines_data)}")

    # Aplicar límite
    lines_to_delete = untracked_v18_lines_data[:limit] if limit else untracked_v18_lines_data
    print(f"  Procesando {len(lines_to_delete)} líneas...")

    # Mostrar y eliminar
    deleted = 0
    delete_errors = 0
    if lines_to_delete:
        print(
            f"\n[1.2] {'Simulando eliminación' if dry_run else 'Eliminando'} "
            f"de líneas sin tracking:"
        )
        print(
            f"  {'#':<4} {'ID':<8} {'Suscripción':<35} "
            f"{'Producto':<30} {'Precio':<10} {'Cant.':<8} {'Desc.'}"
        )
        print(f"  {'-'*4} {'-'*8} {'-'*35} {'-'*30} {'-'*10} {'-'*8} {'-'*8}")

        for idx, line in enumerate(lines_to_delete, 1):
            sub_name = (
                line["sale_subscription_id"][1]
                if line.get("sale_subscription_id")
                else "Sin suscripción"
            )
            prod_name = (
                line["product_id"][1]
                if line.get("product_id")
                else "Sin producto"
            )
            print(
                f"  {idx:<4} {line['id']:<8} {sub_name:<35} {prod_name:<30} "
                f"{line.get('price_unit', 0):<10} "
                f"{line.get('product_uom_qty', 0):<8} "
                f"{line.get('discount', 0)}",
                flush=True,
            )

        # Eliminar en batch
        if not dry_run:
            ids_to_delete = [l["id"] for l in lines_to_delete]
            for off in range(0, len(ids_to_delete), BATCH_SIZE):
                batch = ids_to_delete[off : off + BATCH_SIZE]
                try:
                    odoo_v18.unlink(LINE_MODEL, batch)
                    deleted += len(batch)
                    print(f"  ✅ Eliminadas {len(batch)} líneas (batch {off // BATCH_SIZE + 1})", flush=True)
                except Exception as e:
                    print(f"  ❌ Error eliminando batch: {e}", flush=True)
                    delete_errors += len(batch)
        else:
            deleted = len(lines_to_delete)
            print(f"\n  🔍 (dry-run) Se eliminarían {deleted} líneas")

        print(
            f"\n  Resumen Fase 1: {deleted}/{len(lines_to_delete)} líneas "
            f"{'simuladas' if dry_run else 'eliminadas'}"
        )
        if delete_errors:
            print(f"  Errores: {delete_errors}")
    else:
        print("  ✅ No hay líneas sin tracking para eliminar.")

    # ══════════════════════════════════════════════════════════════════════
    # FASE 2: Re-migrar líneas v13 → v18
    # ══════════════════════════════════════════════════════════════════════
    print("\n" + "=" * 70)
    print("FASE 2: Re-migrar líneas v13 → v18")
    print("=" * 70)

    lines_to_migrate = untracked_v13_lines[:limit] if limit else untracked_v13_lines
    print(f"  Líneas v13 a migrar: {len(lines_to_migrate)}")

    # Pre-cargar productos v18 en una sola petición batch
    print("\n[2.1] Pre-cargando productos v18 (batch)...")
    v13_prod_ids = [
        l["product_id"][0] for l in lines_to_migrate
        if l.get("product_id")
    ]
    product_cache = batch_find_v18_products(v13_prod_ids)
    print(f"  Productos v13 con equivalencia en v18: {len(product_cache)}/{len(set(v13_prod_ids))}")

    # Migrar
    migrated = 0
    migrate_errors = 0
    if lines_to_migrate:
        print(
            f"\n[2.2] {'Simulando migración' if dry_run else 'Migrando'} "
            f"de líneas v13 → v18:"
        )
        print(
            f"  {'#':<4} {'v13 ID':<8} {'Contrato v13':<14} {'Sub v18':<10} "
            f"{'Producto v13':<30} {'Precio':<10} {'Cant.':<8} {'Desc.'}"
        )
        print(
            f"  {'-'*4} {'-'*8} {'-'*14} {'-'*10} "
            f"{'-'*30} {'-'*10} {'-'*8} {'-'*8}"
        )

        for idx, v13_line in enumerate(lines_to_migrate, 1):
            contract_id = (
                v13_line["contract_id"][0]
                if v13_line.get("contract_id")
                else None
            )
            v18_sub_id = v13_to_v18_sub.get(contract_id) if contract_id else None

            prod_name = (
                v13_line["product_id"][1]
                if v13_line.get("product_id")
                else "Sin producto"
            )
            v13_prod_id = (
                v13_line["product_id"][0]
                if v13_line.get("product_id")
                else None
            )

            print(
                f"  {idx:<4} {v13_line['id']:<8} {contract_id or '?':<14} "
                f"{v18_sub_id or '?':<10} {prod_name:<30} "
                f"{v13_line.get('price_unit', 0):<10} "
                f"{v13_line.get('quantity', 0):<8} "
                f"{v13_line.get('discount', 0)}",
                flush=True,
            )

            if not v18_sub_id:
                print(
                    f"       ❌ Suscripción v18 no encontrada para "
                    f"contrato v13 {contract_id}",
                    flush=True,
                )
                migrate_errors += 1
                continue

            vals = {
                "sale_subscription_id": v18_sub_id,
                "name": v13_line.get("name") or "/",
                "price_unit": v13_line.get("price_unit", 0),
                "product_uom_qty": v13_line.get("quantity", 0),
                "discount": v13_line.get("discount", 0),
            }

            # Buscar producto en cache (sin petición extra)
            if v13_prod_id:
                v18_product = product_cache.get(v13_prod_id)
                if v18_product:
                    vals["product_id"] = v18_product["id"]
                    print(
                        f"       🔗 Producto v18: {v18_product['id']} "
                        f"- {v18_product['name']}",
                        flush=True,
                    )
                else:
                    print(
                        f"       ⚠️ Producto v13 {v13_prod_id} ({prod_name}) "
                        f"NO encontrado en v18 via x_v13_id",
                        flush=True,
                    )
                    print(
                        f"       → Se migrará solo con etiqueta (name)",
                        flush=True,
                    )
            else:
                print(
                    f"       ℹ️ Sin producto en v13, se migra solo con "
                    f"etiqueta: '{vals['name']}'",
                    flush=True,
                )

            if not dry_run:
                try:
                    new_v18_id = odoo_v18.create(LINE_MODEL, vals)
                    odoo_v18.create(
                        TRACKING_MODEL,
                        {
                            "name": f"sale.subscription.line:{v13_line['id']}",
                            "model_name": LINE_MODEL,
                            "v18_id": new_v18_id,
                            "v13_id": v13_line["id"],
                        },
                    )
                    print(
                        f"       ✅ Creada línea v18 ID={new_v18_id} + tracking",
                        flush=True,
                    )
                    migrated += 1
                except Exception as e:
                    print(f"       ❌ Error al crear: {e}", flush=True)
                    migrate_errors += 1
            else:
                print(f"       🔍 (dry-run) Se crearía: {vals}", flush=True)
                migrated += 1

        print(
            f"\n  Resumen Fase 2: {migrated}/{len(lines_to_migrate)} líneas "
            f"{'simuladas' if dry_run else 'migradas'}"
        )
        if migrate_errors:
            print(f"  Errores: {migrate_errors}")
    else:
        print("  ✅ No hay líneas v13 sin tracking para migrar.")

    # ══════════════════════════════════════════════════════════════════════
    # RESUMEN FINAL
    # ══════════════════════════════════════════════════════════════════════
    print("\n" + "=" * 70)
    print("RESUMEN FINAL")
    print("=" * 70)
    print(f"  Fase 1 - Líneas v18 sin tracking encontradas: {len(untracked_v18_lines_data)}")
    print(f"  Fase 1 - Líneas {'simuladas' if dry_run else 'eliminadas'}:    {deleted}")
    print(f"  Fase 2 - Líneas v13 sin tracking encontradas: {len(untracked_v13_lines)}")
    print(f"  Fase 2 - Líneas {'simuladas' if dry_run else 'migradas'}:      {migrated}")
    if dry_run:
        print("\n>>> Ejecuta sin --dry-run para aplicar los cambios <<<")
    print("=" * 70)


if __name__ == "__main__":
    main()
