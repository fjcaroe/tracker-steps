"""Exercise policy changes, native purchasing and reception in the QA copy."""

from odoo import Command


assert env.cr.dbname.startswith("MINERIA_T290_QA_")
company = env.ref("base.main_company")
admin = env.ref("base.user_admin")
assert admin.has_group("stock.group_stock_manager") and admin.has_group("purchase.group_purchase_user")
auth = env(user=admin, su=False, context=dict(
    env.context, allowed_company_ids=company.ids, tracking_disable=True,
    mail_create_nosubscribe=True, mail_notify_force_send=False,
))
warehouse = auth["stock.warehouse"].search([("company_id", "=", company.id)])
warehouse.ensure_one()
supplier = env.ref("steps_mining_demo.purchase").partner_id
buy = env.ref("purchase_stock.route_warehouse0_buy")
product = auth["product.product"].create({
    "name": "Rodamiento de prueba T290", "default_code": "QA-T290",
    "is_storable": True, "company_id": company.id, "purchase_ok": True,
    "route_ids": [Command.link(buy.id)],
    "seller_ids": [Command.create({"partner_id": supplier.id, "delay": 0, "price": 100})],
})
policy_action = env.ref("step_inventory_policy.action_policy")
assert policy_action.context == "{'default_trigger': 'manual'}"
policies = auth["stock.warehouse.orderpoint"].with_context(default_trigger="manual")
policy = policies.create({
    "company_id": company.id, "location_id": warehouse.lot_stock_id.id,
    "warehouse_id": warehouse.id, "product_id": product.id, "route_id": buy.id,
    "product_min_qty": 5, "product_max_qty": 10, "qty_multiple": 4,
    "step_inventory_criticality": "critical",
})
assert policy.trigger == "manual" and policy.qty_forecast == 0
# Stock Community rounds to a maximum of 10 for a nonzero maximum.
assert policy.qty_to_order > 0
assert policy in policies.search([("qty_to_order", ">", 0), ("step_inventory_criticality", "=", "critical")])
policy.write({"product_max_qty": 12})
expected = policy.qty_to_order
assert expected == 12
orders = auth["purchase.order.line"]
assert not orders.search_count([("product_id", "=", product.id)])
policy.action_replenish()
line = orders.search([("product_id", "=", product.id)])
line.ensure_one()
assert line.order_id.state == "draft" and line.product_qty == expected
policy.invalidate_recordset()
assert policy.qty_to_order == 0
assert policy not in policies.search([("qty_to_order", ">", 0)])
line.order_id.button_confirm()
receipts = line.order_id.picking_ids
receipts.ensure_one()
receipts.action_assign()
receipts.move_ids.write({"quantity": expected, "picked": True})
receipts.with_context(skip_backorder=True).button_validate()
assert receipts.state == "done"
policy.invalidate_recordset()
assert policy.qty_on_hand == expected and policy.qty_to_order == 0
assert policy.exists() and policy.step_inventory_criticality == "critical"
env.cr.rollback()
print("T290_FLOW_OK", int(expected))
