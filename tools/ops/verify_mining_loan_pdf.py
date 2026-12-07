"""Verify the real Acta de préstamo report as a Mining inventory user."""
from io import BytesIO
from pathlib import Path
from time import monotonic

from odoo.tools.pdf import PdfFileReader


picking = env["stock.picking"].search([("name", "=", "WH/LOAN/00003"), ("is_employee_loan", "=", True)])
picking.ensure_one()
company = picking.company_id
reviewer = env["res.users"].search([("active", "=", True), ("totp_enabled", "=", True)]).filtered(
    lambda user: user.company_ids == company and user.has_group("stock.group_stock_user"),
)[:1]
assert reviewer
record = picking.with_user(reviewer).with_context(allowed_company_ids=company.ids)
menu = env.ref("step_employee_stock_loan.menu_loan_operations")
assert menu.id in record.env["ir.ui.menu"]._visible_menu_ids()
arch = record.get_view(env.ref("stock.view_picking_form").id, "form")["arch"]
assert "action_print_employee_loan" in arch
action = record.action_print_employee_loan()
assert action["report_type"] == "qweb-pdf"
start = monotonic()
pdf, kind = record.env["ir.actions.report"].with_context(force_report_rendering=True)._render_qweb_pdf(
    action["report_name"], [record.id],
)
duration = monotonic() - start
assert kind == "pdf" and pdf.startswith(b"%PDF-") and duration < 25
text = " ".join(" ".join(page.extractText() or "" for page in PdfFileReader(BytesIO(pdf)).pages).split())
assert "WH/LOAN/00003" in text and "Entrega conforme" in text and "Devoluci" in text
Path(OUTPUT).write_bytes(pdf)
env.cr.rollback()
print(f"T297_PDF_OK seconds={duration:.2f} bytes={len(pdf)} version=18.0.1.0.0")
