"""Certify the LRE reform in isolated copies of its three requested targets."""
import argparse
from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import subprocess

from deploy_ecoplantas_pilot import assert_idle
from manage_ecoplantas_greenhouse import TABLES, credentials, deliveries, preserve, snapshot
from move_ecoplantas_to_development import (
    REGISTRY, config, dump, file_hash, get_user, modules, odoo, package_hash,
    put_overlay, query, run, store_copy, write_config,
)
import test_nursery_development as qa
from verify_lre_reform_http import exercise

MODULE = "step_hr_lre_reform"
VERSION = "18.0.1.0.0"
ROOT = Path("/srv/odoo-data/managed-ticket-artifacts/t335-lre-reform")
PREFIX = {"development": "ds", "sys": "sy", "cerro": "ce"}
PROTECTED = TABLES + ("hr_contract", "hr_employee", "hr_payslip", "hr_payslip_line", "hr_payslip_run")


def verify_form_and_menus(conf, db, user, stage):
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
    return {"passed": ["contract_form", "contract_menu", "book_menu", "book_form", "source", "medical_formula"],
            "log_sha256": file_hash(log)}


def review(conf, db, user, stage, port):
    proof = verify_form_and_menus(conf, db, user, stage)
    proof["download"] = exercise(conf, db, user, stage, port)
    proof["passed"].append("http_download")
    return proof


def stage_for(environment, commit):
    return ROOT / ("nursery-dev_" + PREFIX[environment] + commit[:8])


def publish(environment, commit, target):
    stage = stage_for(environment, commit)
    proof = json.loads((stage / "result.json").read_text())
    sources = qa.HERE.parents[1] / MODULE
    package = package_hash(sources)
    for name in PREFIX:
        certified = json.loads((stage_for(name, commit) / "result.json").read_text())
        assert certified["commit"] == commit and certified["package_sha256"] == package
        assert certified["browser"]["download"]["download_verified"] and certified["test_count"] >= 4
        assert certified["browser"]["tool_sha256"] == file_hash(Path(__file__))
    assert any(json.loads((stage_for(name, commit) / "result.json").read_text())["browser"]["download"]["medical_rows"] > 0 for name in PREFIX)
    database, service = target["database"], target["service"]
    original = Path(target["config"])
    previous = modules(database)
    assert previous == proof["browser"]["source_modules"] and MODULE not in previous
    assert file_hash(original) == proof["config_sha256"]
    assert not query(database, "SELECT name FROM ir_module_module WHERE state IN ('to install','to upgrade','to remove')")
    assert package == package_hash(stage / "addons" / MODULE)
    release = Path("/opt/steps-managed/releases") / environment / (commit + "-lre-reform")
    shutil.copytree(stage / "addons", release, ignore=shutil.ignore_patterns("__pycache__"))
    assert package_hash(release / MODULE) == package
    backup = stage / datetime.now(timezone.utc).strftime("publish-%Y%m%dT%H%M%SZ")
    backup.mkdir(mode=0o700)
    shutil.copy2(original, backup / "odoo.conf")
    cfg = config(original)
    user = get_user(service)
    run("systemctl", "stop", service)
    try:
        dump(database, backup / "original.dump")
        run("pg_restore", "--file=/dev/null", backup / "original.dump")
        store_copy(cfg, database, backup / "filestore")
        rows = snapshot(database, tables=PROTECTED)
        passwords, mail = credentials(database), deliveries(database)
        historical, audit = qa.historical_audit(database, rows)
        put_overlay(cfg, release)
        write_config(cfg, original)
        odoo(original, database, user, qa.ODOO, backup / "install.log",
             args=("-i", MODULE, "--stop-after-init"))
        assert modules(database) == dict(previous, **{MODULE: VERSION})
        qa.restore_historical_audit(database, historical, audit)
        preserve(database, rows, passwords, mail, tables=PROTECTED)
        live = verify_form_and_menus(original, database, user, backup)
    except Exception:
        if modules(database) == previous:
            original.write_bytes((backup / "odoo.conf").read_bytes())
        raise
    finally:
        run("systemctl", "start", service)
    assert subprocess.check_output(["systemctl", "is-active", service], text=True).strip() == "active"
    result = {"commit": commit, "version": VERSION, "package_sha256": package,
              "backup": str(backup), "live": live}
    (stage / "published.json").write_text(json.dumps(result))
    print("LRE_PUBLISHED", environment, VERSION, package, flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("environment", choices=tuple(PREFIX))
    parser.add_argument("commit")
    parser.add_argument("--publish", action="store_true")
    args = parser.parse_args()
    assert os.geteuid() == 0 and re.fullmatch(r"[a-f0-9]{40}", args.commit)
    target = REGISTRY["environments"][args.environment]
    token = PREFIX[args.environment] + args.commit[:8]
    with open("/run/lock/steps-environments.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        assert_idle()
        if args.publish:
            publish(args.environment, args.commit, target)
            return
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
