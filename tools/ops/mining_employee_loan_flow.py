"""Exercise individual/mass delivery, signed act and native partial return in a restored copy."""
from datetime import timedelta
from odoo import Command, fields
from odoo.exceptions import UserError

company = env.ref("base.main_company")
types = env["stock.picking.type"].search([("employee_loan", "=", True), ("company_id", "=", company.id)])
types.ensure_one()
source, custody = types.default_location_src_id, types.default_location_dest_id
employee = env["hr.employee"].create({"name": "QA T292 trabajador", "company_id": company.id})
second = env["hr.employee"].create({"name": "QA T292 trabajador 2", "company_id": company.id})
product = env["product.product"].create({"name": "QA T292 herramienta", "is_storable": True, "company_id": company.id})
new = env["product.product"].create({"name": "QA T292 bien sin control de stock", "company_id": company.id})
quant = env["stock.quant"]
quant._update_available_quantity(product, source, 10)
today = fields.Date.today()
picking_model = env["stock.picking"]


def draft(mode, rows):
    return picking_model.create({
        "picking_type_id": types.id, "location_id": source.id, "location_dest_id": custody.id,
        "company_id": company.id, "employee_loan_mode": mode,
        "move_ids": [Command.create({
            "name": item.display_name, "product_id": item.id, "product_uom": item.uom_id.id,
            "product_uom_qty": quantity, "location_id": source.id, "location_dest_id": custody.id,
            "company_id": company.id, **fields,
        }) for item, quantity, fields in rows],
    })


def complete(picking):
    picking.action_confirm()
    picking.action_assign()
    for move in picking.move_ids:
        move.quantity = move.product_uom_qty
        move.picked = True
    picking._action_done()
    assert picking.state == "done"


single = draft("individual", [(product, 3, {})])
try:
    with env.cr.savepoint():
        single.action_confirm()
except UserError:
    pass
else:
    raise AssertionError("Accepted an unidentified borrower")
single.write({"employee_loan_worker_id": employee.id, "employee_loan_delivery": today - timedelta(days=4),
              "employee_loan_due": today - timedelta(days=1)})
complete(single)
original = single.move_ids
assert original.loan_worker_id == employee and original.loan_pending == 3 and original.loan_overdue
assert quant._get_available_quantity(product, source) == 7
assert quant._get_available_quantity(product, custody) == 3
assert single.action_print_employee_loan()["report_name"] == "step_employee_stock_loan.loan_receipt"
output, _format = env["ir.actions.report"]._render_qweb_html("step_employee_stock_loan.loan_receipt", [single.id])
assert all(token in output for token in [b"QA T292 trabajador", b"Recepci", b"Entrega conforme"])
wizard = env["stock.return.picking"].with_context(active_id=single.id, active_model="stock.picking").create({})
wizard.product_return_moves.quantity = 1
returned = picking_model.browse(wizard.action_create_returns()["res_id"])
assert returned.picking_type_id == types.return_picking_type_id
complete(returned)
assert original.loan_pending == 2 and quant._get_available_quantity(product, custody) == 2
mass = draft("mass", [
    (product, 1, {"loan_worker_id": employee.id, "loan_delivery": today, "loan_due": today}),
    (product, 1, {"loan_worker_id": second.id, "loan_delivery": today, "loan_due": today}),
    (new, 1, {"loan_worker_id": second.id, "loan_delivery": today, "loan_due": today}),
])
complete(mass)
assert len(mass.move_ids) == 3 and mass.move_ids.loan_worker_id == employee | second
assert sum(mass.move_ids.mapped("loan_pending")) == 3
proof = env.ref("step_employee_stock_loan.action_employee_loan_balance")
reviewer = env["res.users"].search([("active", "=", True), ("totp_enabled", "=", True)]).filtered(
    lambda user: user.company_ids == company and user.has_group("stock.group_stock_user"),
)[:1]
assert reviewer
user_env = env(user=reviewer, su=False, context=dict(env.context, allowed_company_ids=company.ids))
for menu in ("menu_loan_operations", "menu_employee_loan_balance"):
    assert env.ref("step_employee_stock_loan." + menu).id in user_env["ir.ui.menu"]._visible_menu_ids()
form = user_env["stock.picking"].get_view(env.ref("stock.view_picking_form").id, "form")["arch"]
assert "employee_loan_worker_id" in form and "loan_pending" in proof.domain
assert user_env["stock.picking"].action_employee_loan_operations()["context"]["default_picking_type_id"] == types.id
assert "loan_pending" in proof.domain
env.cr.rollback()
print("CASE_FLOW_OK T292")
