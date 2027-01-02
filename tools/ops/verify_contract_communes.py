"""Verify the contract form and initial web onchange for an authorized user."""
from importlib import import_module
from pathlib import Path
from lxml import etree

try:
    for name, version in EXPECTED.items():
        addon = env["ir.module.module"].search([("name", "=", name)])
        assert addon.state == "installed" and addon.latest_version == version
        assert Path(import_module("odoo.addons." + name).__file__).resolve().parent == (Path(ROOT) / name).resolve()
    payroll = env.ref("hr_work_entry_contract_enterprise.menu_hr_payroll_root")
    users = env["res.users"].search([("share", "=", False), ("id", "!=", 1)])
    for user in users:
        if not user.has_group("hr_contract.group_hr_contract_manager"):
            continue
        model = env["hr.contract"].with_user(user)
        menus = env["ir.ui.menu"].with_user(user)
        entries = menus.browse(list(menus._visible_menu_ids())).filtered(
            lambda menu: menu.action and menu.action._name == "ir.actions.act_window"
            and menu.action.res_model == "hr.contract"
            and menu.parent_path.startswith(payroll.parent_path))
        if entries:
            break
    else:
        raise AssertionError("No visible native Payroll Contracts menu")
    view = model.get_view(env.ref("hr_contract.hr_contract_view_form").id, "form")
    arch = etree.fromstring(view["arch"].encode())
    for field in ("commune_signature_id", "work_commune_id"):
        assert model._fields[field].comodel_name == "res.city"
        assert arch.xpath(f"//field[@name='{field}']")
    cities = model.env["res.city"].search([("country_id.code", "=", "CL"), ("code", "!=", False)], limit=1)
    assert cities
    spec = {
        field: {"fields": {"display_name": {}}}
        for field in ("commune_signature_id", "work_commune_id", "employee_id", "work_region_id")
    }
    model.onchange({}, [], spec)
    print("MANAGEMENT_REGISTRY_OK CONTRACT_COMMUNES")
finally:
    env.cr.rollback()
