"""Verify the deployed T296 dashboard, menu, and native order form."""
from odoo.addons.step_machinery_dashboard.tests.test_dashboard import verify_dashboard

try:
    module = env["ir.module.module"].search([("name", "=", "step_machinery_dashboard")])
    assert module.state == "installed" and module.latest_version == "18.0.1.0.0"
    verify_dashboard(env)
    print('MANAGEMENT_REGISTRY_OK {"ticket": 296, "dashboard": true, "form": true}')
    print("CASE_FLOW_OK T296")
finally:
    env.cr.rollback()
