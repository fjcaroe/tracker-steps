"""Create manual policy examples only on the isolated fictional mining databases."""

import json

from odoo.exceptions import AccessError


assert env.cr.dbname.startswith(("MINERIA_T290_QA_", "MINERIA_T290_NEXT_"))
company = env.ref("base.main_company")
assert company.name == "Prototipo minero T288"
warehouse = env["stock.warehouse"].search([("company_id", "=", company.id)])
warehouse.ensure_one()
admin = env.ref("base.user_admin")
reviewer = env["res.users"].browse(6).exists()
assert admin.has_group("stock.group_stock_manager") and admin.id != 1
assert reviewer.has_group("stock.group_stock_user") and not reviewer.has_group("stock.group_stock_manager")
policies = env["stock.warehouse.orderpoint"].with_user(admin).with_company(company)
records = {}
for code, criticality, minimum, maximum, multiple in (
    ("000-T288-01", "critical", 20, 32, 4),
    ("EPP-DEMO-T289", "essential", 0, 12, 1),
):
    product = env["product.product"].search([("default_code", "=", code), ("company_id", "=", company.id)])
    product.ensure_one()
    policy = policies.with_context(active_test=False).search([
        ("product_id", "=", product.id), ("location_id", "=", warehouse.lot_stock_id.id),
        ("company_id", "=", company.id),
    ])
    policy = policy or policies.create({
        "product_id": product.id, "warehouse_id": warehouse.id,
        "location_id": warehouse.lot_stock_id.id, "company_id": company.id,
        "trigger": "manual", "step_inventory_criticality": criticality,
        "product_min_qty": minimum, "product_max_qty": maximum, "qty_multiple": multiple,
    })
    assert policy.trigger == "manual" and policy.step_inventory_criticality == criticality
    records[code] = {"id": policy.id, "name": product.name, "minimum": minimum, "maximum": maximum}

filter_policy = policies.browse(records["000-T288-01"]["id"])
assert filter_policy.qty_to_order > 0
assert policies.browse(records["EPP-DEMO-T289"]["id"]).qty_to_order == 0
visible = env["ir.ui.menu"].with_user(reviewer)._visible_menu_ids()
assert env.ref("step_inventory_policy.menu_inventory_policy").id in visible
assert env.ref("step_mining_inventory_policy.menu_mining_inventory_policy").id in visible
assert filter_policy.with_user(reviewer).has_access("read")
assert not filter_policy.with_user(reviewer).has_access("write")
try:
    filter_policy.with_user(reviewer).write({"product_min_qty": 25})
except AccessError:
    pass
else:
    raise AssertionError("El perfil de bodega pudo editar una regla de reposición")
assert not env["ir.cron"].search_count([("active", "=", True)])
assert not env["ir.mail_server"].search_count([("active", "=", True)])
env.cr.commit()
print("T290_EXAMPLES " + json.dumps({"database": env.cr.dbname, "examples": records}, ensure_ascii=False))
