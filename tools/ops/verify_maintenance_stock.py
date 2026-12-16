"""Check native maintenance and stock views and exercise a disposable T339 copy."""
import json

from lxml import etree
from odoo import Command, fields
from odoo.exceptions import AccessError, UserError, ValidationError


def must_raise(error, operation):
    try:
        with env.cr.savepoint():
            operation()
    except error:
        return
    raise AssertionError(f"Expected {error.__name__}")


def check_views(user_env, model_name, field_names):
    view = etree.fromstring(user_env[model_name].get_view(view_type="form")["arch"])
    assert all(view.xpath(f"//field[@name='{name}']") for name in field_names), model_name


def check_menu(user_env, model_name):
    menus = user_env["ir.ui.menu"]
    visible = menus.sudo().browse(menus._visible_menu_ids())
    assert visible.filtered(lambda menu: menu.action and menu.action.type == "ir.actions.act_window"
                            and menu.action.res_model == model_name), model_name


def finish(picking, quantity, *, backorder=False):
    move, = picking.move_ids
    move.quantity = quantity
    move.picked = True
    skip = [] if backorder else picking.ids
    picking.with_context(skip_backorder=True, picking_ids_not_to_backorder=skip).button_validate()
    assert picking.state == "done"
    return move


company = env["res.company"].browse(527).exists()
assert company
assert env["ir.module.module"].search([("name", "=", "step_maintenance_stock")]).latest_version == "18.0.1.0.0"
context = dict(env.context, allowed_company_ids=company.ids, tracking_disable=True)
managers = company.user_ids & env.ref("maintenance.group_equipment_manager").users
warehouse_staff = company.user_ids & env.ref("stock.group_stock_user").users
reviewer = managers.filtered(lambda user: user.active and not user.share)[:1]
stock_reviewer = warehouse_staff.filtered(lambda user: user.active and not user.share)[:1]
assert reviewer and stock_reviewer
review = env(user=reviewer.id, su=False, context=context)
warehouse_review = env(user=stock_reviewer.id, su=False, context=context)
actual = review["maintenance.request"].search([("company_id", "=", company.id)], limit=1)
assert actual and actual.step_maintenance_number and actual.step_maintenance_total >= 0
check_views(review, "maintenance.request", [
    "step_maintenance_number", "step_spare_cost", "step_labor_cost", "step_other_cost",
    "step_maintenance_total", "step_labor_ids", "step_expense_ids",
])
check_views(warehouse_review, "maintenance.request", ["mining_dispatch_ids"])
check_views(warehouse_review, "stock.picking", ["mining_maintenance_request_id", "step_maintenance_number"])
check_menu(review, "maintenance.request")
check_menu(warehouse_review, "stock.picking")
report = {"exercised": EXERCISE, "version": "18.0.1.0.0", "native_menus": True, "native_forms": True}

if EXERCISE:
    assert env.cr.dbname.startswith("ECOPLANTAS_DEV_QA_ms")
    setup = env(context=context)
    profile = setup["res.users"].with_context(no_reset_password=True).create({
        "name": "QA T339 Bodega", "login": "qa-t339-stock",
        "company_id": company.id, "company_ids": [Command.set(company.ids)],
        "groups_id": [Command.set([env.ref("stock.group_stock_user").id])],
    })
    warehouse_only = env(user=profile.id, su=False, context=context)
    combined = managers.filtered(
        lambda user: user.active and not user.share and user.has_group("stock.group_stock_user")
    )[:1]
    assert combined, "No existing maintenance manager with Inventory access"
    stock = env(user=combined.id, su=False, context=context)
    warehouse = setup["stock.warehouse"].search([("company_id", "=", company.id)], limit=1)
    source = warehouse.lot_stock_id
    workshop = setup["stock.location"].create({
        "name": "QA T339 Taller", "usage": "internal", "location_id": warehouse.view_location_id.id,
        "company_id": company.id,
    })
    product = setup["product.product"].create({
        "name": "QA T339 Repuesto", "type": "consu", "is_storable": True,
        "company_id": company.id, "standard_price": 12000,
    })
    setup["stock.quant"]._update_available_quantity(product, source, 10)
    equipment = setup["maintenance.equipment"].create({"name": "QA T339 Equipo", "company_id": company.id})
    requests = review["maintenance.request"]
    request = stock["maintenance.request"].create({
        "name": "QA T339 OT", "company_id": company.id, "equipment_id": equipment.id,
        "owner_user_id": combined.id,
    })
    restricted = requests.create({"name": "QA T339 OT restringida", "company_id": company.id,
                                  "equipment_id": equipment.id})
    no_equipment = requests.create({"name": "QA T339 sin equipo", "company_id": company.id,
                                    "owner_user_id": combined.id})
    foreign = env["res.company"].search([("id", "!=", company.id)], limit=1)
    foreign_request = env["maintenance.request"].create({"name": "QA T339 ajena", "company_id": foreign.id})
    pickings = stock["stock.picking"]
    picking = pickings.create({
        "picking_type_id": warehouse.int_type_id.id, "location_id": source.id,
        "location_dest_id": workshop.id, "company_id": company.id,
        "move_ids": [Command.create({
            "name": product.name, "product_id": product.id, "product_uom_qty": 4,
            "product_uom": product.uom_id.id, "location_id": source.id, "location_dest_id": workshop.id,
        })],
    })
    must_raise(ValidationError, lambda: picking.write({"mining_maintenance_request_id": no_equipment.id}))
    must_raise(UserError, lambda: picking.write({"mining_maintenance_request_id": foreign_request.id}))
    must_raise(AccessError, lambda: restricted.with_env(warehouse_only).check_access("read"))
    request.check_access("read")
    picking.mining_maintenance_request_id = request.id
    assert picking.step_maintenance_number == request.step_maintenance_number and request.step_spare_cost == 0
    assert request.with_env(stock).mining_dispatch_ids == picking
    assert "step_spare_cost" not in warehouse_only["maintenance.request"].fields_get()
    picking.action_confirm()
    picking.action_assign()
    first = finish(picking, 3, backorder=True)
    backorder = pickings.search([("backorder_id", "=", picking.id)])
    assert backorder.mining_maintenance_request_id.id == request.id
    assert request.step_spare_cost == 36000
    assert setup["stock.quant"]._get_available_quantity(product, workshop) == 3
    product.standard_price = 15000
    assert request.step_spare_cost == 36000
    must_raise(UserError, lambda: picking.write({"mining_maintenance_request_id": False}))
    must_raise(UserError, lambda: first.write({"step_maintenance_value": 1}))
    must_raise(ValidationError, lambda: request.write({"company_id": foreign.id}))
    finish(backorder, 1)
    assert request.step_spare_cost == 51000

    wizard = stock["stock.return.picking"].with_context(
        active_model="stock.picking", active_id=picking.id, active_ids=picking.ids,
    ).create({"picking_id": picking.id})
    wizard.product_return_moves.quantity = 1
    returned = wizard._create_return()
    assert returned.mining_maintenance_request_id.id == request.id
    finish(returned, 1)
    assert request.step_spare_cost == 39000
    assert setup["stock.quant"]._get_available_quantity(product, workshop) == 3
    assert request.with_env(stock).mining_dispatch_ids == picking | backorder | returned

    employee = setup["hr.employee"].create({"name": "QA T339 Operario", "company_id": company.id})
    task = setup["product.product"].create({
        "name": "QA T339 Labor", "type": "service", "is_labor": True, "company_id": company.id,
    })
    date = fields.Date.today()
    setup["hr.contract"].create({
        "name": "QA T339 Contrato", "employee_id": employee.id, "company_id": company.id,
        "date_start": date, "state": "open", "wage": 1200000,
        "resource_calendar_id": company.resource_calendar_id.id,
    })
    labor = review["step.maintenance.labor"].create({
        "request_id": request.id, "employee_id": employee.id, "task_id": task.id, "date": date, "hours": 2,
    })
    expense = review["step.maintenance.expense"].create({
        "request_id": request.id, "detail": "QA T339 traslado", "quantity": 2, "price_unit": 4000,
    })
    assert labor.amount > 0 and request.step_labor_cost == labor.amount
    assert request.step_other_cost == expense.amount == 8000
    assert request.step_maintenance_total == 39000 + labor.amount + 8000
    report.update(spare_cost=request.step_spare_cost, labor_cost=request.step_labor_cost,
                  other_cost=request.step_other_cost, total=request.step_maintenance_total,
                  remaining_workshop_units=3, return_cost=-12000, backorder_link=True, cost_permissions=True)

env.cr.rollback()
print("MAINTENANCE_STOCK_VERIFIED " + json.dumps(report), flush=True)
