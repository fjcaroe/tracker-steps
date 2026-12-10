"""Verify both entry points using the installed native forms and catalog."""
from pathlib import Path

from lxml import etree
from odoo.modules.module import get_module_path
from odoo.tests import Form

MODULE = "step_mining_ppe_catalog"
module = env["ir.module.module"].search([("name", "=", MODULE), ("state", "=", "installed")])
assert module.latest_version == "18.0.1.0.0"
assert Path(get_module_path(MODULE)).resolve() == (Path(ROOT) / MODULE).resolve()

catalog_menu = env.ref(MODULE + ".menu_ppe_group")
job_menu = env.ref("step_hr.menu_hr_job_custom")
product_menu = env.ref("step_machinery.menu_product_step_machinery")
heads = env["ir.ui.menu"]._visible_menu_ids()
assert {catalog_menu.id, job_menu.id, product_menu.id} <= heads
assert (catalog_menu.action.res_model, job_menu.action.res_model, product_menu.action.res_model) == (
    "step.ppe.group", "hr.job", "product.template",
)
assert not env["ir.model"].search_count([("model", "=", "x_grupo_epp")])
for menu, field_names in (
    (catalog_menu, {"name", "protection"}),
    (job_menu, {"step_job_ppe_line_ids"}),
    (product_menu, {"step_mining_task", "step_task_ppe_line_ids", "step_ppe_group_id"}),
):
    view_id = next(ident for ident, mode in menu.action.views if mode == "form")
    view = env[menu.action.res_model].get_view(view_id, "form")
    tree = etree.fromstring(view["arch"].encode())
    assert field_names <= set(tree.xpath("//field/@name"))

if env.cr.dbname.startswith(("MANAGEMENT_QA_DEVELOPMENT_", "MINERIA_T306_QA_", "MINERIA_T306_NEXT_")):
    group = env["step.ppe.group"].create({"name": "T306 QA", "protection": "Cabeza"})
    ppe = env["product.template"].create({"name": "T306 QA", "step_epp": True, "step_ppe_group_id": group.id})
    job = env["hr.job"].create({"name": "T306 QA", "company_id": env.company.id})
    task = env["product.template"].create({
        "name": "T307 QA", "type": "service", "is_labor": True, "grupo_labor": "manten",
        "step_mining_task": True,
    })
    with Form(job) as job_form:
        with job_form.step_job_ppe_line_ids.new() as line:
            line.product_id = ppe.product_variant_id
            line.quantity = 2
    with Form(task) as task_form:
        with task_form.step_task_ppe_line_ids.new() as line:
            line.product_id = ppe.product_variant_id
            line.quantity = 1
    assert job.step_job_ppe_line_ids.quantity == 2
    assert task.step_task_ppe_line_ids.quantity == 1
    assert job.step_job_ppe_line_ids.product_id == task.step_task_ppe_line_ids.product_id
    assert job.step_job_ppe_line_ids.uom_id == ppe.uom_id
    assert task.step_task_ppe_line_ids.protection == "Cabeza"
else:
    env["step.ppe.group"].search([], limit=1).read(["name", "protection"])
    env["product.template"].search([("step_epp", "=", True)], limit=1).read(["step_ppe_protection"])
env.cr.rollback()
print("MANAGEMENT_REGISTRY_OK mining PPE catalog", flush=True)
print("CASE_FLOW_OK T306", flush=True)
