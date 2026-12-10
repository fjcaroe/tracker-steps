"""Verify the native employee entry point and the mining-company switch."""
from pathlib import Path

from lxml import etree
from odoo.modules.module import get_module_path
from odoo.tests import Form

module = "step_mining_personnel"
installed = env["ir.module.module"].search([("name", "=", module), ("state", "=", "installed")])
assert installed.latest_version == "18.0.1.0.0"
assert Path(get_module_path(module)).resolve() == (Path(ROOT) / module).resolve()

action = env.ref("hr.open_view_employee_list_my")
menu = env["ir.ui.menu"].search([("action", "=", f"ir.actions.act_window,{action.id}")])
assert set(menu.ids) & env["ir.ui.menu"]._visible_menu_ids()
form_id = next(view_id for view_id, mode in action.views if mode == "form")
employees = env[action.res_model]
tree = etree.fromstring(employees.get_view(form_id, "form")["arch"].encode())
page = tree.xpath("//page[@name='step_mining_personnel']")
assert len(page) == 1 and page[0].get("invisible") == "not step_mining_company"
assert set(page[0].xpath(".//field/@name")) == {
    "driving_license", "step_mining_license_class", "step_mining_license_number",
    "step_mining_license_expiry", "step_mining_operator", "step_mining_driver",
}

database = env.cr.dbname
if database.startswith(("MANAGEMENT_QA_DEVELOPMENT_", "MINERIA_T309_QA_", "MINERIA_T309_NEXT_")):
    company = env.company
    if database.startswith("MINERIA_"):
        assert company.step_mining_company
    else:
        company.step_mining_company = True
    employee = employees.create({
        "name": "T309 QA", "company_id": company.id, "country_id": env.ref("base.cl").id,
        "identification_id": "11.111.111-1", "gender": "other", "birthday": "1990-01-01",
    })
    with Form(employee, view=form_id or None) as form:
        form.step_mining_license_class = "A4"
        form.step_mining_license_number = "T309-QA"
        form.step_mining_license_expiry = "2030-12-31"
        form.step_mining_operator = True
        form.step_mining_driver = True
    employee.driving_license = b"aW1hZ2U="
    employee.invalidate_recordset()
    assert employee.step_mining_license_number == "T309-QA"
    assert employee.step_mining_operator and employee.step_mining_driver
    assert employee.driving_license == b"aW1hZ2U="
else:
    if database == "MINERIA_T288":
        assert env.company.step_mining_company
    employee = employees.search([("company_id", "=", env.company.id)], limit=1)
    if employee:
        assert employee.step_mining_company == employee.company_id.step_mining_company

env.cr.rollback()
print("MANAGEMENT_REGISTRY_OK mining personnel", flush=True)
print("CASE_FLOW_OK T309", flush=True)
