"""Verify the native maintenance menu, cost tabs and vendor bill on a disposable copy."""
from datetime import date

from lxml import etree
from odoo import Command
from odoo.exceptions import AccessError, UserError, ValidationError


def must_raise(error, operation):
    try:
        with env.cr.savepoint():
            operation()
    except error:
        return
    raise AssertionError(f"Expected {error.__name__}")


is_copy = env.cr.dbname.startswith(("ECOPLANTAS_DEV_QA_", "MINERIA_T338_QA_", "MINERIA_T338_NEXT_"))
is_mining = env.cr.dbname.startswith("MINERIA_")
company = env["res.company"].browse(1 if is_mining else 527).exists()
assert company
assert env["ir.module.module"].search([("name", "=", "step_maintenance_costs")]).latest_version == "18.0.1.0.0"
users = company.user_ids & env.ref("maintenance.group_equipment_manager").users
reviewer = users.filtered(lambda user: user.active and not user.share)[:1]
assert reviewer, "No maintenance manager in the target company"
context = dict(env.context, allowed_company_ids=company.ids, tracking_disable=True)
review = env(user=reviewer.id, su=False, context=context)
model = review["maintenance.request"]
actual = model.search([("company_id", "=", company.id)], limit=1)
assert actual
actual.check_access("read")
views = etree.fromstring(model.get_view(view_type="form")["arch"])
assert views.xpath("//page[@name='step_maintenance_labor']//field[@name='hourly_rate']")
assert views.xpath("//page[@name='step_maintenance_expenses']//field[@name='step_expense_ids']")
if is_mining and reviewer.has_group("stock.group_stock_user"):
    assert views.xpath("//page[@name='mining_dispatch']")
menus = review["ir.ui.menu"]._visible_menu_ids()
maintenance_menus = review["ir.ui.menu"].sudo().browse(menus).filtered(
    lambda menu: menu.action and menu.action.type == "ir.actions.act_window"
    and menu.action.res_model == "maintenance.request"
)
assert maintenance_menus
if EXERCISE:
    assert is_copy
    setup = env(context=context)
    profile = setup["res.users"].with_context(no_reset_password=True).create({
        "name": "QA T338 maintenance accounting", "login": "qa-t338-maintenance",
        "company_id": company.id, "company_ids": [Command.set(company.ids)],
        "groups_id": [Command.set([
            env.ref("maintenance.group_equipment_manager").id,
            env.ref("account.group_account_invoice").id,
        ])],
    })
    operator = setup["hr.employee"].create({"name": "QA T338 employee", "company_id": company.id})
    service = setup["product.product"].create({
        "name": "QA T338 service", "type": "service", "is_labor": True, "company_id": company.id,
        "purchase_ok": True,
    })
    supplier = setup["res.partner"].create({"name": "QA T338 supplier", "company_id": company.id})
    user = env(user=profile.id, su=False, context=context)
    request = user["maintenance.request"].create({"name": "QA T338 OT", "company_id": company.id})
    labor = user["step.maintenance.labor"]
    visit = date(2026, 12, 15)
    labor_values = {"request_id": request.id, "employee_id": operator.id, "task_id": service.id,
                    "date": visit, "hours": 3}
    must_raise(ValidationError, lambda: labor.create(labor_values))
    must_raise(AccessError, lambda: labor.create(dict(labor_values, hourly_rate=10)))
    contract = setup["hr.contract"].create({
        "name": "QA T338 contract", "employee_id": operator.id, "company_id": company.id,
        "date_start": date(2026, 12, 1), "state": "open", "wage": 1200000,
        "resource_calendar_id": company.resource_calendar_id.id,
    })
    line = labor.create(labor_values)
    rate = contract.cost_hora
    assert rate > 0 and abs(line.hourly_rate - rate) < 0.000001
    rate = line.hourly_rate
    contract.wage = 1440000
    assert line.hourly_rate == rate and contract.cost_hora != rate

    expense = user["step.maintenance.expense"]
    cash = expense.create({"request_id": request.id, "detail": "QA traslado", "date": visit, "price_unit": 1000})
    must_raise(UserError, cash.action_open_vendor_bill)
    common = {"request_id": request.id, "partner_id": supplier.id, "product_id": service.id,
              "date": visit, "document_type": "invoice", "reference": "QA338-01"}
    first = expense.create(dict(common, detail="QA inspección", quantity=2, price_unit=3500))
    second = expense.create(dict(common, detail="QA servicio", quantity=3, price_unit=1800))
    expected = company.currency_id.round(3 * rate) + 1000 + 7000 + 5400
    assert request.step_extra_cost == expected
    form = etree.fromstring(user["maintenance.request"].get_view(view_type="form")["arch"])
    assert form.xpath("//page[@name='step_maintenance_expenses']//button[@name='action_open_vendor_bill']")
    action = first.action_open_vendor_bill()
    assert action["res_model"] == "account.move"
    bill = user["account.move"].browse(action["res_id"])
    assert bill.move_type == "in_invoice" and bill.state == "draft" and bill.partner_id == supplier
    assert bill.amount_untaxed == 12400 and len(bill.invoice_line_ids) == 2
    assert second.action_open_vendor_bill()["res_id"] == bill.id
    must_raise(UserError, lambda: first.write({"price_unit": 1}))
    must_raise(UserError, first.unlink)
    must_raise(UserError, request.unlink)
env.cr.rollback()
print("MAINTENANCE_COSTS_VERIFIED", flush=True)
