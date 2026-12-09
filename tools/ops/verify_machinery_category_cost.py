"""Check native navigation and cost calculation on the prepared Development copies."""
from pathlib import Path

from lxml import etree
from odoo.modules.module import get_module_path
from odoo.tests import Form

module_name = "step_machinery_category_cost"
module = env["ir.module.module"].search([("name", "=", module_name), ("state", "=", "installed")])
assert module.latest_version == "18.0.1.0.0"
assert Path(get_module_path(module_name)).resolve() == (Path(ROOT) / module_name).resolve()
menu = env.ref("step_machinery_category_cost.menu_machinery_categories")
assert menu.active and menu.parent_id == env.ref("step_machinery.step_machinery_maestros")
assert menu.action == env.ref("fleet.fleet_vehicle_model_category_action")
categories = env[menu.action.res_model]
view = env.ref("fleet.fleet_vehicle_model_category_view_form")
arch = etree.fromstring(categories.get_view(view.id, "form")["arch"].encode())
page, = arch.xpath("//page[@name='step_category_hourly_cost']")
for field_name in ("step_fuel_product_id", "step_monthly_consumption_ids",
                   "step_monthly_provision_ids", "step_standard_hour_cost"):
    assert page.xpath(f".//field[@name='{field_name}']"), field_name

if env.cr.dbname.startswith(("MANAGEMENT_QA_", "MINERIA_T300_QA_", "MINERIA_T300_NEXT_")):
    category = categories.create({"name": "T300 Cost Verification"})
    concept = env["type.service.machinery"].create({"name": "T300 Cost Verification"})
    with Form(category, view=view.id) as form:
        form.step_fuel_liters_per_hour = 8
        form.step_fuel_unit_cost = 1000
        form.step_standard_monthly_hours = 160
        with form.step_monthly_consumption_ids.new() as line:
            line.service_id = concept
            line.monthly_amount = 320000
        with form.step_monthly_provision_ids.new() as line:
            line.service_id = concept
            line.hourly_amount = 5000
    assert category.step_standard_hour_cost == 15000
    assert category.step_monthly_consumption_ids.company_id == env.company
    assert category.step_monthly_provision_ids.company_id == env.company
    print("T300_CATEGORY_COST_FLOW_OK 15000", flush=True)
else:
    assert categories.search_count([("name", "=", "T300 Cost Verification")]) == 0
    categories.search([], limit=1).read(["step_standard_hour_cost"])
env.cr.rollback()
print("MANAGEMENT_REGISTRY_OK machinery category cost", flush=True)
print("CASE_FLOW_OK T300", flush=True)
