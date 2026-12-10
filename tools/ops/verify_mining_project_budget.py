"""Verify that the project and task entry points resolve the released views."""
from pathlib import Path

from lxml import etree
from odoo.modules.module import get_module_path

module = "step_mining_project_budget"
prefix = module + "."
installed = env["ir.module.module"].search([("name", "=", module), ("state", "=", "installed")])
assert installed.latest_version == "18.0.1.0.1"
assert Path(get_module_path(module)).resolve() == (Path(ROOT) / module).resolve()
menu = env.ref(prefix + "menu_projects")
expected_parent = env.ref("step_mining_logistics.menu_mining_root", raise_if_not_found=False)
assert menu.parent_id == (expected_parent or env.ref(prefix + "menu_mining"))
group = env.ref("project.group_project_manager")
user = env["res.users"].search([("id", ">", 1), ("groups_id", "in", group.ids)], limit=1)
assert user, "Requires an existing Project administrator"
scoped = env(user=user.id, context=dict(env.context, allowed_company_ids=user.company_id.ids))
assert menu.id in scoped["ir.ui.menu"]._visible_menu_ids()
action = scoped["ir.actions.act_window"]._for_xml_id(prefix + "action_mining_projects")
assert menu.action.id == action["id"]
assert action["domain"] == "[('mining_project', '=', True)]"
for model in ("project.project", "project.task"):
    arch = etree.fromstring(scoped[model].get_view(view_type="form")["arch"].encode())
    assert arch.xpath("//page[@name='mining_budget']//field[@name='mining_budget_line_ids']")
    if model == "project.project":
        field, = arch.xpath("//field[@name='mining_budget_date']")
        assert field.get("readonly") != "1"
    if model == "project.task" and "grupo_variedad_id" in scoped[model]._fields:
        assert all("mining_project" in node.get("invisible", "")
                   for node in arch.xpath("//field[@name='grupo_variedad_id' or @name='variedad_id']"))
assert not env["project.project"].search_count([("mining_project", "=", True), ("mining_budget_date", "=", False)])
assert not env["project.project"].search_count([("name", "=", "T302 Relave")])
env.cr.rollback()
print("MANAGEMENT_REGISTRY_OK mining project budget", flush=True)
print("CASE_FLOW_OK T304", flush=True)
