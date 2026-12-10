"""Check native navigation and cost calculation on the prepared Development copies."""
from pathlib import Path

from lxml import etree
from odoo.modules.module import get_module_path
from odoo.tests import Form

module_name = "step_machinery_category_cost"
module = env["ir.module.module"].search([("name", "=", module_name), ("state", "=", "installed")])
assert module.latest_version == "18.0.1.0.2"
assert Path(get_module_path(module_name)).resolve() == (Path(ROOT) / module_name).resolve()
menu = env.ref("step_machinery_category_cost.menu_machinery_categories")
assert menu.active and menu.parent_id == env.ref("step_machinery.step_machinery_maestros")
group = env.ref("fleet.fleet_group_manager")
user = env["res.users"].search([("id", ">", 1), ("groups_id", "in", group.ids)], order="id", limit=1)
assert user, "Expected an authorized Fleet manager"
scoped = env(user=user.id, context=dict(env.context, allowed_company_ids=user.company_id.ids))
assert menu.id in scoped["ir.ui.menu"]._visible_menu_ids()
action = scoped["ir.actions.act_window"]._for_xml_id("step_machinery_category_cost.action_machinery_categories")
assert action["id"] == menu.action.id
assert [kind for _, kind in action["views"]] == ["list", "form"]
categories = scoped[action["res_model"]]
views = categories.get_views(action["views"])["views"]
assert views["list"]["id"] == env.ref("step_machinery_category_cost.view_machinery_category_list").id
assert not etree.fromstring(views["list"]["arch"].encode()).get("editable")
view_id = views["form"]["id"]
assert view_id == env.ref("fleet.fleet_vehicle_model_category_view_form").id
arch = etree.fromstring(views["form"]["arch"].encode())
page, = arch.xpath("//page[@name='step_category_hourly_cost']")
for field_name in ("step_fuel_product_id", "step_monthly_consumption_ids",
                   "step_monthly_provision_ids", "step_standard_hour_cost",
                   "step_fuel_kilometers_per_liter", "step_standard_kilometer_cost"):
    assert page.xpath(f".//field[@name='{field_name}']"), field_name

if env.cr.dbname.startswith(("MANAGEMENT_QA_", "MINERIA_T300_QA_", "MINERIA_T300_NEXT_")):
    category = categories.create({"name": "T300 Cost Verification"})
    concept = env["type.service.machinery"].create({"name": "T300 Cost Verification", "company_id": False})
    with Form(category, view=view_id) as form:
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
    assert category.step_monthly_consumption_ids.company_id == scoped.company
    assert category.step_monthly_provision_ids.company_id == scoped.company
    print("T300_CATEGORY_COST_FLOW_OK 15000", flush=True)
    if "step_mining_vehicle_kind" in categories._fields:
        category.step_mining_vehicle_kind = "truck"
        with Form(category, view=view_id) as form:
            form.step_fuel_kilometers_per_liter = 5
            form.step_standard_monthly_kilometers = 8000
        assert category.step_monthly_consumption_ids.kilometer_amount == 40
        assert category.step_standard_kilometer_cost == 240
        category.step_mining_vehicle_kind = "pickup"
        assert category.step_cost_by_kilometer
        print("T312_CATEGORY_KILOMETER_FLOW_OK 240", flush=True)
else:
    assert categories.search_count([("name", "=", "T300 Cost Verification")]) == 0
    categories.search([], limit=1).read(["step_standard_hour_cost"])
    if "step_mining_vehicle_kind" in categories._fields:
        vehicles = categories.search([("step_mining_vehicle_kind", "in", ("truck", "pickup"))])
        assert all(vehicles.mapped("step_cost_by_kilometer"))
        vehicles.read(["step_standard_kilometer_cost"])
env.cr.rollback()
print("MANAGEMENT_REGISTRY_OK machinery category cost", flush=True)
print("CASE_FLOW_OK T300", flush=True)
