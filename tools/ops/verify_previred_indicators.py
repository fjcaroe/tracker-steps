"""Check the native payroll indicator menu and try the real import in QA."""

from datetime import date
from importlib import import_module
import json
from pathlib import Path

from lxml import etree


try:
    for name, version in EXPECTED.items():
        module = env["ir.module.module"].search([("name", "=", name)])
        assert module.state == "installed" and module.latest_version == version
        addon = import_module("odoo.addons." + name)
        assert Path(addon.__file__).resolve().parent == (Path(ROOT) / name).resolve()

    managers = env["res.users"].search([("share", "=", False), ("id", "!=", 1)]).filtered(
        lambda user: user.has_group("hr_payroll.group_hr_payroll_manager")
    )
    model = env["previred.indicator"]
    for manager in managers:
        menu_model = env["ir.ui.menu"].with_user(manager)
        menus = menu_model.browse(list(menu_model._visible_menu_ids()))
        menu = menus.filtered(
            lambda item: item.action and item.action._name == "ir.actions.act_window"
            and item.action.res_model == model._name
        )
        if menu:
            model = model.with_user(manager)
            break
    else:
        raise AssertionError("The native indicator menu is missing for payroll managers")

    form = etree.fromstring(model.get_view(view_type="form")["arch"].encode())
    assert form.xpath("//button[@name='action_scraping_previred'][@type='object']")
    fields_to_check = {
        "uf_value_on_month": 41439.89,
        "utm_value": 72440,
        "uta_value": 869280,
        "capital_tasa_dependiente": 11.44,
        "uno_tasa_pagar": 10.56,
        "renta_protegida": 0.90,
        "tasa_sis": 1.79,
        "expectativa_vida": 0.71,
        "tramo_a": 22601,
        "tramo_b": 13870,
        "tramo_c": 4382,
    }
    visible = set(form.xpath("//field/@name"))
    assert fields_to_check.keys() <= visible
    executed = env.cr.dbname.startswith("MANAGEMENT_QA_")
    if executed:
        period = date(2026, 11, 1)
        record = model.search([("date", ">=", period), ("date", "<", date(2026, 12, 1))])
        assert len(record) <= 1, "Duplicate November indicators require review"
        if not record:
            record = model.create({"name": "T251 verification", "date": period})
        original = (record.id, record.date, record.name)
        action = record.action_scraping_previred()
        assert action["params"]["type"] == "success"
        assert (record.id, record.date, record.name) == original
        assert all(record[field] == expected for field, expected in fields_to_check.items())
    print("MANAGEMENT_REGISTRY_OK " + json.dumps({
        "ticket": 251, "versions": EXPECTED, "form_and_menu": True,
        "november_import_tested": executed,
    }))
finally:
    env.cr.rollback()
