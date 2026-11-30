"""Verify the effective Contracts form and the native payroll menu."""

from importlib import import_module
import json
from pathlib import Path

from lxml import etree


try:
    for name, version in EXPECTED.items():
        addon = env["ir.module.module"].search([("name", "=", name)])
        assert addon.state == "installed" and addon.latest_version == version
        source = Path(import_module("odoo.addons." + name).__file__).resolve().parent
        assert source == (Path(ROOT) / name).resolve()

    users = env["res.users"].search([("share", "=", False), ("id", "!=", 1)]).filtered(
        lambda user: user.has_group("hr_contract.group_hr_contract_manager")
    )
    payroll = env.ref("hr_work_entry_contract_enterprise.menu_hr_payroll_root")
    for manager in users:
        menus = env["ir.ui.menu"].with_user(manager)
        visible = menus.browse(list(menus._visible_menu_ids()))
        entries = visible.filtered(
            lambda menu: menu.action and menu.action._name == "ir.actions.act_window"
            and menu.action.res_model == "hr.contract"
            and menu.parent_path.startswith(payroll.parent_path)
        )
        if entries:
            model = env["hr.contract"].with_user(manager)
            break
    else:
        raise AssertionError("El menú Contratos de Nómina no está visible para RR. HH.")

    form = model.get_view(env.ref("hr_contract.hr_contract_view_form").id, "form")
    tree = etree.fromstring(form["arch"].encode())
    after_analytics = tree.xpath("//field[@name='analytic_account_id']/following-sibling::*[1]")
    assert any(node.get("name") == "termination_cause_id" for node in after_analytics)
    assert tree.xpath("//header/button[@name='action_request_expiry']")
    wizard = env["step.hr.contract.expiry"].with_user(manager).get_view(
        env.ref("step_payroll_contract_cause.view_contract_expiry_wizard").id, "form",
    )
    assert etree.fromstring(wizard["arch"].encode()).xpath("//field[@name='cause_id']")
    print("MANAGEMENT_REGISTRY_OK " + json.dumps({
        "ticket": 253, "versions": EXPECTED, "form_and_menu": True,
    }))
finally:
    env.cr.rollback()
