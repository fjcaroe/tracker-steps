"""Verify all phases of the section G audit on the private QA database."""
from odoo import Command, fields
from odoo.exceptions import AccessError, UserError, ValidationError

company = env.ref("base.main_company")
warehouse = env["stock.warehouse"].search([("company_id", "=", company.id)], limit=1)
role = env.ref("step_mining_audit.group_audit_participant")
reviewer = env["res.users"].search([("active", "=", True), ("totp_enabled", "=", True)]).filtered(
    lambda user: user.company_ids == company and user.has_group("step_mining_audit.group_audit_manager"),
)
reviewer.ensure_one()
users = env["res.users"].with_context(no_reset_password=True, tracking_disable=True, mail_create_nosubscribe=True)
corrector, stranger = users.create([
    {"name": "QA Bodega T293", "login": "qa-bodega-t293", "company_id": company.id,
     "company_ids": [Command.set(company.ids)], "groups_id": [Command.set(role.ids)]},
    {"name": "QA Sin Asignación T293", "login": "qa-ajeno-t293", "company_id": company.id,
     "company_ids": [Command.set(company.ids)], "groups_id": [Command.set(role.ids)]},
])
ctx = dict(env.context, allowed_company_ids=company.ids, mail_create_nosubscribe=True)
operator = env(user=reviewer, su=False, context=ctx)
ledger = operator["step.mining.audit"]
for key in ["menu_root", "menu_audits", "menu_findings"]:
    assert env.ref("step_mining_audit." + key).id in operator["ir.ui.menu"]._visible_menu_ids()
arch = ledger.get_view(env.ref("step_mining_audit.audit_form").id, "form")["arch"]
assert all(key in arch for key in ["line_ids", "finding_ids", "action_issue_report"])
audit = ledger.create({
    "warehouse_id": warehouse.id, "shift": "both", "scope": "Ensayo ficticio de bodega",
    "auditor_id": reviewer.id, "logistics_id": corrector.id, "contract_manager_id": corrector.id,
})
assert len(audit.line_ids) == 10
assert not env(user=stranger, su=False, context=ctx)["step.mining.audit"].search([("id", "=", audit.id)])


def rejects(action, errors):
    try:
        with env.cr.savepoint():
            action()
    except errors:
        return
    raise AssertionError("The workflow accepted incomplete or unassigned evidence")


rejects(audit.action_start, UserError)
audit.write({"opening_notes": "Inicio del ensayo", "logistics_notified": True})
audit.action_start()
audit.line_ids.write({"result": "yes", "evidence": "Muestra de registro revisada"})
check = audit.line_ids[:1]
check.result = "no"
audit.write({"closing_notes": "Reunión de cierre de ejemplo", "report_notes": "Acuerdo del caso ficticio"})
rejects(audit.action_issue_report, UserError)
values = {
    "audit_id": audit.id, "line_id": check.id, "severity": "critical",
    "description": "Hallazgo ficticio T293", "cause": "Control documental faltante",
    "evidence": "Registro ficticio", "action_plan": "Restituir el control",
    "responsible_id": corrector.id, "due_date": fields.Date.today(),
}
findings = operator["step.mining.audit.finding"]
rejects(lambda: findings.create(values), ValidationError)
finding = findings.create({**values, "stop_record": "Registro de detención y aviso simulados"})
audit.action_issue_report()
rejects(audit.action_close, UserError)
rejects(audit.action_acknowledge, AccessError)
audit.with_user(corrector).action_acknowledge()
finding.with_user(corrector).write({"completed_evidence": "Control restituido, registro del ensayo"})
finding.with_user(corrector).action_corrected()
finding.effectiveness = "Verificación de la acción contra el criterio"
finding.action_verify()
audit.action_close()
assert audit.state == "done" and finding.verified_by_id == reviewer
rejects(lambda: finding.write({"effectiveness": "Cambio no autorizado"}), UserError)
output, _format = operator["ir.actions.report"]._render_qweb_html("step_mining_audit.audit_report", [audit.id])
assert b"Hallazgo ficticio T293" in output and b"Acuerdo del caso ficticio" in output
env.cr.rollback()
print("CASE_FLOW_OK T293")
