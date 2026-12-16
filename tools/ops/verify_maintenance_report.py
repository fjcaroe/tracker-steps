"""Verify the native pivot, grouping and values in the maintenance report."""
import json
from datetime import date

from lxml import etree
from odoo import Command


is_mining = env.cr.dbname.startswith("MINERIA_")
company = env["res.company"].browse(1 if is_mining else 527).exists()
assert company
context = dict(env.context, allowed_company_ids=company.ids, tracking_disable=True)
setup = env(context=context)
group = env.ref("maintenance.group_equipment_manager")
reviewer = (company.user_ids & group.users).filtered(
    lambda user: user.id > 1 and user.active and not user.share and user.has_group("stock.group_stock_user")
)[:1]
assert reviewer
user = env(user=reviewer.id, su=False, context=context)
report = user["step.maintenance.report"]
menu = env.ref("step_maintenance_report.menu_maintenance_order_report")
assert menu.id in user["ir.ui.menu"]._visible_menu_ids()
assert menu.action.res_model == report._name
for view_type, field in (("pivot", "order_number"), ("list", "total_cost"), ("search", "request_id")):
    view = etree.fromstring(report.get_view(view_type=view_type)["arch"])
    assert view.xpath("//field[@name=$field]", field=field)
version = env["ir.module.module"].search([("name", "=", "step_maintenance_report"), ("state", "=", "installed")])
assert version.latest_version == "18.0.1.0.0"
assert report.search_count([("company_id", "!=", company.id)]) == 0
assert report.search_count([("kind", "=", "order")])
result = {"exercised": EXERCISE, "native_pivot": True}
if EXERCISE:
    assert env.cr.dbname.startswith(("ECOPLANTAS_DEV_QA_", "MINERIA_T340_QA_", "MINERIA_T340_NEXT_"))
    order_date = date(2026, 12, 16)
    equipment = setup["maintenance.equipment"].create({"name": "QA T340 Equipo", "company_id": company.id})
    request_values = {"company_id": company.id, "request_date": order_date, "equipment_id": equipment.id}
    order = user["maintenance.request"].create(dict(request_values, name="QA T340", duration=4))
    empty = user["maintenance.request"].create(dict(request_values, name="QA T340 vacía", duration=2))
    employee = setup["hr.employee"].create({"name": "QA T340 Operario", "company_id": company.id})
    setup["hr.contract"].create({
        "name": "QA T340 Contrato", "employee_id": employee.id, "company_id": company.id,
        "date_start": order_date, "state": "open", "wage": 1200000,
        "resource_calendar_id": company.resource_calendar_id.id,
    })
    task = setup["product.product"].create({
        "name": "QA T340 Labor", "type": "service", "is_labor": True, "company_id": company.id,
    })
    labor = user["step.maintenance.labor"].create({
        "request_id": order.id, "employee_id": employee.id, "date": order_date,
        "task_id": task.id, "hours": 2,
    })
    expense = user["step.maintenance.expense"].create({
        "request_id": order.id, "detail": "QA T340 traslado", "quantity": 2, "price_unit": 4000,
    })
    warehouse = setup["stock.warehouse"].search([("company_id", "=", company.id)], limit=1)
    source = warehouse.lot_stock_id
    workshop = setup["stock.location"].create({
        "name": "QA T340 Taller", "usage": "internal", "location_id": warehouse.view_location_id.id,
        "company_id": company.id,
    })
    product = setup["product.product"].create({
        "name": "QA T340 Repuesto", "type": "consu", "is_storable": True,
        "company_id": company.id, "standard_price": 12000,
    })
    setup["stock.quant"]._update_available_quantity(product, source, 10)
    picking_types = setup["stock.picking.type"]
    picking_type = warehouse.int_type_id
    if is_mining:
        picking_type = picking_types.search([("mining_maintenance_dispatch", "=", True),
                                            ("warehouse_id", "=", warehouse.id)], limit=1)
    assert picking_type
    picking = user["stock.picking"].create({
        "picking_type_id": picking_type.id, "location_id": source.id,
        "location_dest_id": workshop.id, "company_id": company.id,
        "mining_maintenance_request_id": order.id,
        "move_ids": [Command.create({
            "name": product.name, "product_id": product.id, "product_uom_qty": 3,
            "product_uom": product.uom_id.id, "location_id": source.id, "location_dest_id": workshop.id,
        })],
    })

    def complete(transfer):
        transfer.action_confirm()
        transfer.action_assign()
        transfer.move_ids.quantity = transfer.move_ids.product_uom_qty
        transfer.move_ids.picked = True
        transfer.button_validate()
        assert transfer.state == "done"

    complete(picking)
    assert picking.move_ids.step_maintenance_value == 36000
    product.standard_price = 15000
    return_wizard = user["stock.return.picking"].with_context(active_model="stock.picking",
        active_id=picking.id, active_ids=picking.ids).create({"picking_id": picking.id})
    return_wizard.product_return_moves.quantity = 1
    returned = return_wizard._create_return()
    assert returned.mining_maintenance_request_id == order
    complete(returned)
    assert returned.move_ids.step_maintenance_value == -12000

    env.flush_all()
    domain = [("request_id", "in", (order.id, empty.id))]
    aggregates = ["order_number:count_distinct", "duration:sum", "labor_cost:sum",
                  "expense_cost:sum", "spare_cost:sum", "total_cost:sum", "unvalued_moves:sum"]
    expected = (2, 6, labor.amount, expense.amount, 24000, labor.amount + expense.amount + 24000, 0)
    assert report._read_group(domain, [], aggregates) == [expected]
    assert report._read_group(domain + [("employee_id", "=", employee.id)], [], ["labor_hours:sum"]) == [(2,)]
    assert report._read_group(domain + [("product_id", "=", product.id)], [], ["spare_cost:sum"]) == [(24000,)]
    assert len(report._read_group(domain, ["request_date:week", "stage_id", "equipment_id"], ["order_number:count_distinct"])) == 1
    if is_mining:
        assert report.search_count([("unvalued_moves", ">", 0), ("request_id", "not in", (order.id, empty.id))])
    result.update(distinct_orders=2, hours=6, spare_value=24000)
env.cr.rollback()
print("MAINTENANCE_REPORT_VERIFIED " + json.dumps(result), flush=True)
