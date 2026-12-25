"""Certify the LRE reform in isolated copies of its three requested targets."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import re

from deploy_ecoplantas_pilot import assert_idle
from manage_ecoplantas_greenhouse import TABLES
from move_ecoplantas_to_development import REGISTRY, file_hash, modules, odoo, package_hash
import test_nursery_development as qa
from verify_lre_reform_http import exercise

MODULE = "step_hr_lre_reform"
VERSION = "18.0.1.0.0"
ROOT = Path("/srv/odoo-data/managed-ticket-artifacts/t335-lre-reform")
PREFIX = {"development": "ds", "sys": "sy", "cerro": "ce"}
PROTECTED = TABLES + ("hr_contract", "hr_employee", "hr_payslip", "hr_payslip_line", "hr_payslip_run")


def review(conf, db, user, stage, port):
    script = """
from lxml import etree
from odoo.addons.step_hr_lre_reform.tools.lre import reform_row
assert env['ir.module.module'].search([('name','=','step_hr_lre_reform')]).latest_version == '18.0.1.0.0'
menu = env.ref('step_hr_remuneration_book.menu_hr_payroll_libro_remuneraciones_steps')
native = env.ref('l10n_cl_simpledigital_payroll.menu_hr_payroll_libro_remuneraciones')
assert native.action == menu.action and native.groups_id == menu.groups_id
users = env['res.users'].search([('active','=',True),('share','=',False),('id','!=',1)])
for manager in users:
    if not manager.has_group('step_hr_remuneration_book.group_remuneration_book_full'):
        continue
    if menu.id not in env['ir.ui.menu'].with_user(manager)._visible_menu_ids():
        continue
    menus = env['ir.ui.menu'].with_user(manager).browse(list(env['ir.ui.menu'].with_user(manager)._visible_menu_ids()))
    if menus.filtered(lambda m: m.action and m.action._name == 'ir.actions.act_window' and m.action.res_model == 'hr.contract'):
        contract = env['hr.contract'].with_user(manager)
        arch = etree.fromstring(contract.get_view(view_type='form')['arch'])
        assert arch.xpath('//page[@name="steps_ssp"]//field[@name="step_ssp_date"]')
        wizard = env['step.hr.remuneration.book.wizard'].with_user(manager)
        assert wizard.get_view(view_type='form')['arch']
        assert env['step.remuneration.book.extractor'].official_csv_source()[0] == 'l10n_cl_simpledigital_payroll'
        break
else:
    raise AssertionError('No authorized payroll manager with both real menus')
assert reform_row({'4155': 21360, '4157': 8640}, {'SIS': 21360, 'EXP_VIDA': 8640}, 'Si', '01/08/2025', 1200000)['5410'] == 30000
env.cr.rollback()
print('LRE_FORM_MENU_SOURCE_OK')
"""
    log = stage / "lre-functional-review.log"
    odoo(conf, db, user, qa.ODOO, log, script)
    assert "LRE_FORM_MENU_SOURCE_OK" in log.read_text()
    download = exercise(conf, db, user, stage, port)
    return {"passed": ["contract_form", "contract_menu", "book_menu", "book_form", "source", "medical_formula", "http_download"],
            "log_sha256": file_hash(log), "download": download}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("environment", choices=tuple(PREFIX))
    parser.add_argument("commit")
    args = parser.parse_args()
    assert os.geteuid() == 0 and re.fullmatch(r"[a-f0-9]{40}", args.commit)
    target = REGISTRY["environments"][args.environment]
    token = PREFIX[args.environment] + args.commit[:8]
    with open("/run/lock/steps-environments.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        assert_idle()
        previous = modules(target["database"])
        assert MODULE not in previous
        qa.MODULE = MODULE
        ROOT.mkdir(mode=0o751, exist_ok=True)

        def verify(conf, db, user, stage, port):
            proof = review(conf, db, user, stage, port)
            assert modules(target["database"]) == previous
            return dict(proof, source_modules=previous, tool_sha256=file_hash(Path(__file__)))

        qa.check(token, commit=args.commit, review=verify, keep_failed_copy=True,
                 protected_tables=PROTECTED, validation_root=ROOT, target=target)
        print("LRE_QA_OK", args.environment, package_hash(qa.HERE.parents[1] / MODULE), flush=True)


if __name__ == "__main__":
    main()
