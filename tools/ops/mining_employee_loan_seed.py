"""Configure the native custody operation only in the isolated mining pilot."""
import json

company = env.ref("base.main_company")
assert company.name == "Prototipo minero T288"
warehouse = env["stock.warehouse"].search([("company_id", "=", company.id)], limit=2)
warehouse.ensure_one()
locations = env["stock.location"]
custody = locations.search([("employee_loan_custody", "=", True), ("company_id", "=", company.id)])
if not custody:
    custody = locations.create({
        "name": "Préstamo", "usage": "internal", "location_id": warehouse.view_location_id.id,
        "company_id": company.id, "employee_loan_custody": True,
    })
custody.ensure_one()
types = env["stock.picking.type"]
returned = types.search([("warehouse_id", "=", warehouse.id), ("sequence_code", "=", "LPRET")])
if not returned:
    returned = types.create({
        "name": "Devolución de préstamo", "code": "internal", "sequence_code": "LPRET",
        "warehouse_id": warehouse.id, "default_location_src_id": custody.id,
        "default_location_dest_id": warehouse.lot_stock_id.id,
    })
returned.ensure_one()
outgoing = types.search([("warehouse_id", "=", warehouse.id), ("employee_loan", "=", True)])
if not outgoing:
    outgoing = types.create({
        "name": "Salida a préstamo", "code": "internal", "sequence_code": "LOAN",
        "warehouse_id": warehouse.id, "default_location_src_id": warehouse.lot_stock_id.id,
        "default_location_dest_id": custody.id, "return_picking_type_id": returned.id,
        "employee_loan": True,
    })
outgoing.ensure_one()
assert outgoing.return_picking_type_id == returned
assert outgoing.default_location_dest_id == custody
outgoing._check_employee_loan_type()
env.cr.commit()
print("CASE_SEED " + json.dumps({"operation": outgoing.id, "custody": custody.id, "company": company.id}))
