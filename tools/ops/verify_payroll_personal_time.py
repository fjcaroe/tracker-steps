"""Verify the native Payroll Time Off action for an existing payroll manager."""

from importlib import import_module
import json
from pathlib import Path

from lxml import etree

from odoo.tools.safe_eval import safe_eval


try:
    for name, version in EXPECTED.items():
        addon = env["ir.module.module"].search([("name", "=", name)])
        assert addon.state == "installed" and addon.latest_version == version
        actual = Path(import_module("odoo.addons." + name).__file__).resolve().parent
        assert actual == (Path(ROOT) / name).resolve()
    action = env.ref("hr_payroll_holidays.hr_leave_work_entry_action")
    context = safe_eval(action.context)
    assert context.get("step_payroll_require_active_contract")
    assert context.get("search_default_to_defer") and context.get("hide_employee_name")
    users = env["res.users"].search([("share", "=", False), ("id", "!=", 1)]).filtered(
        lambda user: user.has_group("hr_payroll.group_hr_payroll_manager")
    )
    for manager in users:
        menu = env["ir.ui.menu"].with_user(manager)
        entry = menu.browse(list(menu._visible_menu_ids())).filtered(lambda item: item.action == action)
        if entry:
            model = env["hr.leave"].with_user(manager).with_context(**context)
            break
    else:
        raise AssertionError("The native Time Off payroll menu is missing for payroll managers")
    view = model.get_view(env.ref("hr_holidays.hr_leave_view_form_manager").id, "form")
    fields = etree.fromstring(view["arch"].encode()).xpath(
        "//field[@name='employee_id'][@widget='many2one_avatar_user']"
    )
    assert len(fields) == 1 and "contract_ids" in fields[0].get("domain", "")
    print("MANAGEMENT_REGISTRY_OK " + json.dumps({
        "ticket": 252, "versions": EXPECTED, "form_and_menu": True,
    }))
finally:
    env.cr.rollback()
