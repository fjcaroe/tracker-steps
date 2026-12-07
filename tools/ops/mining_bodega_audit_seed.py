"""Configure the existing review account in the mining pilot only."""
import json
from odoo import Command

company = env.ref("base.main_company")
assert company.name == "Prototipo minero T288"
reviewer = env["res.users"].search([("active", "=", True), ("totp_enabled", "=", True)]).filtered(
    lambda user: user.company_ids == company and user.has_group("base.group_system"),
)
reviewer.ensure_one()
reviewer.with_context(no_reset_password=True, tracking_disable=True).write({
    "groups_id": [Command.link(env.ref("step_mining_audit.group_audit_manager").id)],
})
env.cr.commit()
print("CASE_SEED " + json.dumps({"reviewer": reviewer.id, "company": company.id}))
