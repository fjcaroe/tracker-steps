"""Run in the Odoo shell after the joint release. Read-only, including on Desarrollo."""
from importlib import import_module
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

from odoo import fields

for module, version in EXPECTED.items():
    assert Path(import_module("odoo.addons." + module).__file__).resolve().parent == Path(ROOT) / module
    assert env["ir.module.module"].search([
        ("name", "=", module), ("state", "=", "installed"),
    ]).latest_version == version

company = env["res.company"].browse(COMPANY_ID).exists()
assert company.step_nursery_company
accountants = company.user_ids & env.ref("step_nursery_operations.group_nursery_manager").users
accountants &= env.ref("step_ecoplantas_greenhouse.group_greenhouse").users
reviewer = accountants.filtered(lambda u: u.id != 1 and u.active and not u.share and u.has_group("account.group_account_user"))[:1]
assert reviewer
review = env(user=reviewer.id, su=False, context=dict(env.context, allowed_company_ids=company.ids))
menu = review.ref("step_nursery_operations.menu_eco_invoice_margin")
assert menu.id in review["ir.ui.menu"]._visible_menu_ids()
moves = review["account.move"]
views = moves.get_views(menu.action.views, options={"action_id": menu.action.id})["views"]
assert "step_nursery_invoice_margin" in views["list"]["arch"]
assert "action_nursery_original_invoice" in views["form"]["arch"]
invoices = moves.search([("company_id", "=", company.id), ("state", "=", "posted"),
                         ("move_type", "in", ["out_invoice", "out_refund"])], limit=20)
invoices.read(["step_nursery_cost_status", "step_nursery_sales_cost", "step_nursery_invoice_margin"])
for kind in ("purchases", "sales"):
    day = fields.Date.today()
    wizard = review["step.account.monthly.book"].new({"book": kind, "month": str(day.month), "year": day.year})
    with ZipFile(BytesIO(wizard._xlsx(accounting=True))) as workbook:
        assert "xl/worksheets/sheet4.xml" in workbook.namelist()
    if env.cr.dbname.startswith("ECOPLANTAS_DEV_QA_nf"):
        saved = review["step.account.monthly.book"].create({"book": kind, "month": str(day.month), "year": day.year})
        assert saved.action_open_accounting()["res_model"] == "account.move"
        assert saved.action_download_accounting()["target"] == "download"

operators = env.ref("helpdesk.group_helpdesk_user").users.filtered(lambda u: u.id != 1 and u.active and not u.share)
assert operators
support = env(user=operators[0].id, su=False, context=dict(env.context, allowed_company_ids=operators[0].company_id.ids))
queue = support.ref("step_helpdesk_followup.menu_followup")
assert queue.id in support["ir.ui.menu"]._visible_menu_ids()
tickets = support["helpdesk.ticket"]
ui = tickets.get_views(queue.action.views, options={"action_id": queue.action.id})["views"]
assert "steps_review_requested" in ui["list"]["arch"] and "graph" in ui
assert "action_steps_resolution" in ui["form"]["arch"]
tickets.search([("close_date", "=", False)], limit=5).read(["steps_age", "steps_response_delay"])
env.cr.rollback()
print("NURSERY_MEETING_OK", len(invoices))
