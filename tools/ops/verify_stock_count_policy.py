"""Check the effective Inventory menu, physical count actions and form views."""
from pathlib import Path

from lxml import etree
from odoo.modules.module import get_module_path

module = "step_stock_count_policy"
prefix = module + "."
version = env["ir.module.module"].search([("name", "=", module), ("state", "=", "installed")])
assert version.latest_version == "18.0.1.0.0"
assert Path(get_module_path(module)).resolve() == (Path(ROOT) / module).resolve()
group = env.ref("stock.group_stock_manager")
user = env["res.users"].search([("id", ">", 1), ("groups_id", "in", group.ids)], limit=1)
assert user, "Requires an existing Inventory administrator"
scoped = env(user=user.id, context=dict(env.context, allowed_company_ids=user.company_id.ids))
menu_ids = scoped["ir.ui.menu"]._visible_menu_ids()
for menu in ("menu_count_calendar", "menu_count_schedule", "menu_count_kpi"):
    assert env.ref(prefix + menu).id in menu_ids, menu
for model, field in (("product.template", "step_count_override"), ("product.category", "step_count_frequency"),
                     ("step.stock.count.planner", "user_ids"), ("step.stock.count.plan", "assignment_ids")):
    arch = etree.fromstring(scoped[model].get_view(view_type="form")["arch"].encode())
    assert arch.xpath(f"//field[@name='{field}']"), model
assert not env["step.stock.count.plan"].search_count([("name", "like", "T303 Repuesto")])
env.cr.rollback()
print("MANAGEMENT_REGISTRY_OK stock count policy", flush=True)
print("CASE_FLOW_OK T303", flush=True)
