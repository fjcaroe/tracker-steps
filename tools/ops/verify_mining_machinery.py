"""Verify the menu loads the mining view on the native machinery record."""
from pathlib import Path

from lxml import etree
from odoo.modules.module import get_module_path

module = "step_mining_machinery"
installed = env["ir.module.module"].search([("name", "=", module), ("state", "=", "installed")])
assert installed.latest_version == "18.0.1.0.0"
assert Path(get_module_path(module)).resolve() == (Path(ROOT) / module).resolve()

menu = env.ref(module + ".menu_mining_machinery")
assert menu.id in env["ir.ui.menu"]._visible_menu_ids()
view_id = next(view for view, mode in menu.action.views if mode == "form")
arch = etree.fromstring(env[menu.action.res_model].get_view(view_id, "form")["arch"].encode())
assert {
    "step_mining_project_id", "step_mining_category_id", "step_mining_task_id",
    "step_mining_product_id", "step_mining_activity_id", "step_mining_quantity",
    "step_mining_kilometers", "step_mining_cost_usd",
} <= set(arch.xpath("//field/@name"))
assert set(arch.xpath("//header/button/@name")) >= {"action_progress", "action_listo", "action_cost"}
combined = env["ir.ui.view"].browse(view_id)._get_combined_arch()
assert combined.xpath("//header/button[@name='action_conta'][@groups='account.group_account_user']")

if env.cr.dbname.startswith("MINERIA_"):
    assert env.company.step_mining_company
    categories = env["fleet.vehicle.model.category"].search([("step_mining_vehicle_kind", "!=", False)])
    assert {"machine", "truck", "pickup"} <= set(categories.mapped("step_mining_vehicle_kind"))

env.cr.rollback()
print("MANAGEMENT_REGISTRY_OK mining machinery", flush=True)
print("CASE_FLOW_OK T310", flush=True)
