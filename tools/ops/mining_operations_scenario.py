"""Seed fictional records in the isolated T289 copy and roll back its flow tests."""

import json

from odoo import Command
from odoo.exceptions import AccessError, UserError


existing_mail = env["mail.mail"].search([]).ids
assert env.cr.dbname.startswith("MINERIA_T289_QA_")
company = env.ref("base.main_company")
assert company.name == "Prototipo minero T288"
reviewer = env["res.users"].browse(6).exists()
assert reviewer.company_ids == company and not reviewer.has_group("base.group_system")
reviewer.write({"groups_id": [Command.link(env.ref(xmlid).id) for xmlid in (
    "hr.group_hr_user", "fleet.fleet_group_user", "step_labor_protection.group_labor_user",
)]})
assert not reviewer.has_group("hr.group_hr_manager")
assert not reviewer.has_group("maintenance.group_equipment_manager")
assert not reviewer.has_group("fleet.fleet_group_manager")
assert not reviewer.has_group("step_labor_protection.group_labor_confidential")
env["ir.cron"].search([("active", "=", True)]).active = False
env["ir.mail_server"].search([("active", "=", True)]).active = False
assert env["mail.mail"].search([]).ids == existing_mail
env = env(context=dict(env.context, allowed_company_ids=company.ids, mail_create_nosubscribe=True,
                       mail_notify_force_send=False, tracking_disable=True))
warehouse = env["stock.warehouse"].search([("company_id", "=", company.id)])
warehouse.ensure_one()
employee = env["hr.employee"].create({
    "name": "Trabajadora piloto T289", "company_id": company.id, "is_propio": True,
    "job_title": "Operadora de equipo",
})
brand = env["fleet.vehicle.model.brand"].create({"name": "Marca piloto T289"})
vehicle_model = env["fleet.vehicle.model"].create({"name": "CamiÃ³n piloto T289", "brand_id": brand.id})
vehicle = env["fleet.vehicle"].create({
    "model_id": vehicle_model.id, "company_id": company.id, "license_plate": "PILOTO-T289",
    "driver_id": reviewer.partner_id.id, "es_maquina": True,
})
product = env["product.product"].create({
    "name": "Casco piloto T289", "default_code": "EPP-DEMO-T289", "company_id": company.id,
    "is_storable": True, "mining_ppe": True,
})
operation = env["stock.picking.type"].create({
    "name": "Entrega de EPP", "code": "outgoing", "sequence_code": "EPP",
    "warehouse_id": warehouse.id, "mining_ppe": True, "return_picking_type_id": warehouse.in_type_id.id,
    "default_location_src_id": warehouse.lot_stock_id.id,
    "default_location_dest_id": env.ref("stock.stock_location_customers").id,
})
destination = operation.default_location_dest_id
source = operation.default_location_src_id
picking = env["stock.picking"].create({
    "origin": "DEMO T289 EPP", "picking_type_id": operation.id, "location_id": source.id,
    "location_dest_id": destination.id, "mining_ppe_employee_id": employee.id,
    "mining_ppe_reason": "initial",
    "move_ids": [Command.create({
        "name": product.name, "product_id": product.id, "product_uom": product.uom_id.id,
        "product_uom_qty": 1, "location_id": source.id, "location_dest_id": destination.id,
    })],
})
dispatch = env.ref("steps_mining_demo.dispatch")
driver = env["res.partner"].create({"name": "Chofer piloto T289", "step_chofer": True, "company_id": company.id})
auth = env(user=reviewer, su=False)
carrier = env["res.partner"].create({
    "name": "Transportes piloto T289", "step_carga": True, "company_id": company.id,
})
defaults = dispatch.with_env(auth).action_create_dispatch_guide()["context"]
guide = auth["step.dispatch.guide"].with_context(**defaults).create({
    "external_folio": "DEMO-T289", "carrier_id": carrier.id,
    "driver_partner_id": driver.id, "vehicle_id": vehicle.id,
})
assert guide.picking_id == dispatch and guide.line_ids.product_id == dispatch.move_ids.product_id
assert company.dispatch_dte_provider == "third_party"
env.cr.commit()

menus = {
    "empleados": "step_mining_operations.menu_employees",
    "proteccion": "step_mining_operations.menu_protection",
    "flota": "step_mining_operations.menu_fleet",
    "guia": "step_mining_operations.menu_dispatch",
    "epp": "step_mining_operations.menu_ppe",
}
visible = auth["ir.ui.menu"]._visible_menu_ids()
assert all(env.ref(xmlid).id in visible for xmlid in menus.values())
result = {
    "database": env.cr.dbname, "menus": menus,
    "records": {"empleados": employee.id, "flota": vehicle.id, "guia": guide.id, "epp": picking.id},
}
assert "step_work_schedule" in auth["hr.employee"].get_view(view_type="form")["arch"]
assert vehicle.with_env(auth).has_access("read")
assert "es_maquina" in auth["fleet.vehicle"].get_view(view_type="form")["arch"]
assert "mining_ppe_employee_id" in auth["stock.picking"].get_view(view_type="form")["arch"]
assert env.ref("step_mining_operations.action_ppe").with_env(auth).run()["context"]["default_picking_type_id"] == operation.id
try:
    auth["step.labor.karin.case"].search_count([])
except AccessError:
    pass
else:
    raise AssertionError("El perfil de revisiÃ³n puede consultar casos confidenciales")

before = auth["res.users"].get_step_labor_dashboard()["mining_ppe"]["total"]
quant = env["stock.quant"]
quant._update_available_quantity(product, source, 3)
issued = picking.with_env(auth)
issued.action_confirm()
issued.move_ids.write({"quantity": 1, "picked": True})
for fields, message in [
    ({"mining_ppe_employee_id": False}, "trabajador activo"),
    ({"mining_ppe_reason": False}, "motivo"),
]:
    try:
        with env.cr.savepoint():
            issued.write(fields)
            issued.with_context(skip_backorder=True).button_validate()
    except UserError as error:
        assert message in str(error)
    else:
        raise AssertionError("Se validÃ³ una entrega de EPP incompleta")
issued.with_context(skip_backorder=True).button_validate()
assert issued.state == "done" and issued.date_done and issued.mining_ppe_employee_id == employee
assert quant._get_available_quantity(product, source) == 2
assert auth["res.users"].get_step_labor_dashboard()["mining_ppe"]["total"] == before + 1
guide.action_confirm()
assert guide.state == "confirmed" and guide.truck_plate == vehicle.license_plate
assert guide.picking_id == dispatch and guide.invoice_status != "invoiced"
env.cr.rollback()
assert picking.state == "draft" and guide.state == "draft"
assert not env["ir.cron"].search_count([("active", "=", True)])
assert not env["ir.mail_server"].search_count([("active", "=", True)])
assert env["mail.mail"].search([]).ids == existing_mail
print("T289_SCENARIO_OK " + json.dumps(result))
