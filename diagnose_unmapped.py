"""
Diagnóstico: investigar las líneas sin tracking y sus productos.
Compara producto v18 (x_v13_id), líneas v13 del contrato, y la línea v18 ya tracked.
"""

import sys
import os

sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from connections import odoo_v13, odoo_v18

LINE_MODEL = "sale.subscription.line"
TRACKING_MODEL = "migration.tracking"
V13_LINE_MODEL = "contract.line"


def main():
    print("=" * 70)
    print("DIAGNÓSTICO: PRODUCTO MISMATCH")
    print("=" * 70)

    # Obtener IDs sin tracking
    all_v18_ids = set(odoo_v18.search(LINE_MODEL, []))
    tracking_recs = []
    count = odoo_v18.search_count(TRACKING_MODEL, [("model_name", "=", LINE_MODEL)])
    for off in range(0, count, 200):
        batch = odoo_v18.search_read(
            TRACKING_MODEL,
            [("model_name", "=", LINE_MODEL)],
            fields=["v18_id"],
            offset=off,
            limit=200,
        )
        tracking_recs.extend(batch)
    tracked_ids = set(t["v18_id"] for t in tracking_recs)
    unmapped_ids = sorted(all_v18_ids - tracked_ids)

    # Leer primeras 50 líneas sin tracking
    unmapped_lines = odoo_v18.read(
        LINE_MODEL,
        unmapped_ids[:50],
        [
            "id",
            "product_id",
            "price_unit",
            "product_uom_qty",
            "discount",
            "sale_subscription_id",
        ],
    )

    # Filtrar solo V13/SUB
    v13_lines_sample = [
        l
        for l in unmapped_lines
        if l.get("sale_subscription_id") and "V13/SUB" in l["sale_subscription_id"][1]
    ][:10]

    print(f"\nAnalizando {len(v13_lines_sample)} líneas de ejemplo...\n")

    for line in v13_lines_sample:
        v18_line_id = line["id"]
        sub_id = line["sale_subscription_id"][0]
        sub_name = line["sale_subscription_id"][1]
        v18_prod_id = line["product_id"][0] if line.get("product_id") else None
        v18_prod_name = line["product_id"][1] if line.get("product_id") else "?"

        print(f"{'─' * 70}")
        print(f"Línea v18 ID={v18_line_id} (SIN tracking)")
        print(f"  Suscripción: {sub_name} (ID={sub_id})")
        print(f"  Producto v18: ID={v18_prod_id}, Nombre: {v18_prod_name}")
        print(
            f"  Precio: {line.get('price_unit')}, Cant: {line.get('product_uom_qty')}, Desc: {line.get('discount')}"
        )

        # Obtener x_v13_id del producto v18
        x_v13_id = None
        if v18_prod_id:
            prod_data = odoo_v18.read("product.product", [v18_prod_id], ["x_v13_id"])
            x_v13_id = prod_data[0].get("x_v13_id") if prod_data else None
            print(f"  product.product x_v13_id: {x_v13_id}")

            # Buscar también via migration.tracking de product.product
            prod_tracking = odoo_v18.search_read(
                TRACKING_MODEL,
                [("model_name", "=", "product.product"), ("v18_id", "=", v18_prod_id)],
                fields=["v13_id"],
                limit=1,
            )
            prod_v13_via_tracking = (
                prod_tracking[0]["v13_id"] if prod_tracking else None
            )
            print(f"  product.product via tracking: {prod_v13_via_tracking}")

        # Buscar contrato v13
        sub_tracking = odoo_v18.search_read(
            TRACKING_MODEL,
            [("model_name", "=", "sale.subscription"), ("v18_id", "=", sub_id)],
            fields=["v13_id"],
            limit=1,
        )
        if not sub_tracking:
            print(f"  ⚠️ Sin tracking para la suscripción")
            continue

        v13_contract_id = sub_tracking[0]["v13_id"]
        print(f"  Contrato v13 ID: {v13_contract_id}")

        # Obtener TODAS las líneas del contrato v13
        v13_line_ids = odoo_v13.search(
            V13_LINE_MODEL, [("contract_id", "=", v13_contract_id)]
        )
        v13_contract_lines = odoo_v13.read(
            V13_LINE_MODEL,
            v13_line_ids,
            ["id", "product_id", "quantity", "price_unit", "discount", "name"],
        )

        print(f"\n  Líneas del contrato v13 ({len(v13_contract_lines)}):")
        for cl in v13_contract_lines:
            cl_prod_id = cl["product_id"][0] if cl.get("product_id") else None
            cl_prod_name = cl["product_id"][1] if cl.get("product_id") else "?"
            cl_tracked = odoo_v18.search_read(
                TRACKING_MODEL,
                [("model_name", "=", LINE_MODEL), ("v13_id", "=", cl["id"])],
                fields=["v18_id"],
                limit=1,
            )
            tracked_to = cl_tracked[0]["v18_id"] if cl_tracked else None
            print(
                f"    v13 line ID={cl['id']}: "
                f"product_id={cl_prod_id} ({cl_prod_name}), "
                f"precio={cl.get('price_unit')}, cant={cl.get('quantity')}, desc={cl.get('discount')} "
                f"→ tracked_to_v18={tracked_to}"
            )

        # Mostrar todas las líneas v18 de esta suscripción
        all_sub_v18_ids = odoo_v18.search(
            LINE_MODEL, [("sale_subscription_id", "=", sub_id)]
        )
        print(f"\n  Todas las líneas v18 de esta suscripción ({len(all_sub_v18_ids)}):")
        all_sub_v18 = odoo_v18.read(
            LINE_MODEL,
            all_sub_v18_ids,
            ["id", "product_id", "price_unit", "product_uom_qty", "discount"],
        )
        for ed in all_sub_v18:
            eprod_id = ed["product_id"][0] if ed.get("product_id") else None
            eprod_name = ed["product_id"][1] if ed.get("product_id") else "?"
            has_tracking = ed["id"] in tracked_ids
            # Get x_v13_id for this product
            ep_x_v13 = None
            if eprod_id:
                ep_data = odoo_v18.read("product.product", [eprod_id], ["x_v13_id"])
                ep_x_v13 = ep_data[0].get("x_v13_id") if ep_data else None
            print(
                f"    v18 ID={ed['id']}: prod_v18={eprod_id} (x_v13_id={ep_x_v13}) ({eprod_name}), "
                f"precio={ed.get('price_unit')}, cant={ed.get('product_uom_qty')}, desc={ed.get('discount')} "
                f"{'✅ tracked' if has_tracking else '❌ NO tracked'}"
            )

    print(f"\n{'=' * 70}")
    print("FIN DIAGNÓSTICO")
    print(f"{'=' * 70}")


if __name__ == "__main__":
    main()
