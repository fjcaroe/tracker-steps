"""Verify the native job entry point and a configured company in Development QA."""
from pathlib import Path
from datetime import date

from lxml import etree
from odoo.modules.module import get_module_path
from odoo.tests import Form

name = "step_hr_job_company_cost"
module = env["ir.module.module"].search([("name", "=", name), ("state", "=", "installed")])
assert module.latest_version == "18.0.1.0.1"
assert Path(get_module_path(name)).resolve() == (Path(ROOT) / name).resolve()
menu = env.ref("step_hr.menu_hr_job_custom")
assert menu.active and menu.action == env.ref("hr.action_hr_job")
role = env.ref("hr.group_hr_manager")
manager = env["res.users"].search([("id", ">", 1), ("groups_id", "in", role.ids)], limit=1)
assert manager
scoped = env(user=manager.id, context=dict(env.context, allowed_company_ids=manager.company_id.ids))
assert menu.id in scoped["ir.ui.menu"]._visible_menu_ids()
action = menu.action.with_env(scoped)
view_id, = [view_id for view_id, view_type in action.views if view_type == "form"]
assert "list" in [view_type for _, view_type in action.views]
view = scoped["hr.job"].get_view(view_id, "form")
arch = etree.fromstring(view["arch"].encode())
assert arch.xpath("//page[@name='step_job_company_cost']//field[@name='step_cost_hourly']")
if env.cr.dbname.startswith(("MANAGEMENT_QA_", "MINERIA_T301_QA_", "MINERIA_T301_NEXT_")):
    company = env.ref("base.main_company")
    jobs = env["hr.job"].with_company(company)
    job = jobs.create({"name": "T301 Cost Verification", "company_id": company.id})
    with Form(job, view=view["id"]) as form:
        form.step_cost_period = date(2026, 11, 1)
        form.step_cost_scheme = "project"
        form.step_cost_wage = 551000
        form.step_cost_gratuity = 142750
        form.step_cost_other_taxable = 20000
        form.step_cost_other_nontaxable = 50000
    assert not job.step_cost_status, job.step_cost_status
    assert job.step_cost_taxable == 713750 and job.step_cost_currency_id.name == "CLP"
    assert job.step_cost_sis_rate == 1.79 and round(job.step_cost_insurance_rate, 2) == 4.61
    assert job.step_cost_employer_rate == company.rate_base + company.rate_additional
    assert job.step_cost_ias == 59455 and job.step_cost_vacation == 33289
    assert round(job.step_cost_daily,2) == round(job.step_cost_monthly / job.step_cost_workdays,2)
    assert round(job.step_cost_hourly,2) == round(job.step_cost_monthly / job.step_cost_workhours,2)
    print("T301_JOB_COST_FLOW_OK", job.step_cost_monthly, job.step_cost_workdays, flush=True)
else:
    assert env["hr.job"].search_count([("name", "=", "T301 Cost Verification")]) == 0
    scoped["hr.job"].search([],limit=1).read(["step_cost_status"])
env.cr.rollback()
print("MANAGEMENT_REGISTRY_OK job company cost", flush=True)
print("CASE_FLOW_OK T301", flush=True)
