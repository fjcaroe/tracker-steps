"""Verify the installed native employee movement form and salary rule."""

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

    action = env.ref("l10n_cl_simpledigital_payroll.action_hr_employee_movement")
    form = env.ref("l10n_cl_simpledigital_payroll.view_hr_employee_movement_form")
    managers = env["res.users"].search([("share", "=", False), ("id", "!=", 1)]).filtered(
        lambda user: user.has_group("hr_payroll.group_hr_payroll_manager")
    )
    for manager in managers:
        menus = env["ir.ui.menu"].with_user(manager)
        visible = menus.browse(list(menus._visible_menu_ids()))
        if visible.filtered(lambda menu: menu.action == action):
            model = env[action.res_model].with_user(manager)
            break
    else:
        raise AssertionError("Movimientos de Empleados is unavailable to payroll managers")
    view = model.get_view(form.id, "form")
    tree = etree.fromstring(view["arch"].encode())
    hours, = tree.xpath("//field[@name='movement_line_ids']/list/field[@name='hours']")
    amount = hours.getnext()
    assert hours.get("optional") is None and not hours.get("column_invisible")
    assert amount.get("name") == "amount" and amount.get("readonly") == "is_amount_readonly"
    assert env["hr.employee.movement.type"].search_count([
        ("name", "in", ["Horas extra manual", "Horas extras no pactadas"]),
        ("earn_type", "=", "imponible"),
        ("salary_rule_id.active", "=", True),
    ])
    print("MANAGEMENT_REGISTRY_OK " + json.dumps({
        "ticket": 254, "versions": EXPECTED, "form_and_menu": True,
    }))
finally:
    env.cr.rollback()
