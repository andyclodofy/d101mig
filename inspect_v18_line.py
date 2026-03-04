import sys
import os

# Add parent directory to path
sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from connections import odoo_v18

# Inspect fields of sale.subscription.line
print("Inspecting sale.subscription.line fields...")
fields = odoo_v18.fields_get(
    "sale.subscription.line", ["name", "product_id", "x_v13_id", "order_id"]
)

print("Fields found:", fields.keys())

# Also verify if x_v13_id exists on product.product
print("\nInspecting product.product fields...")
product_fields = odoo_v18.fields_get("product.product", ["x_v13_id"])
print("Product fields found:", product_fields.keys())
