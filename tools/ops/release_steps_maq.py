"""Install the certified Steps MAQ package in the authorized Desarrollo company."""

import argparse
import ast
from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
from urllib.request import urlopen

from deploy_ecoplantas_pilot import assert_idle
from manage_ecoplantas_greenhouse import TABLES, credentials, deliveries, preserve, snapshot
from move_ecoplantas_to_development import (
    HERE, TARGET, config, dump, file_hash, get_user, modules, odoo, package_hash,
    put_overlay, query, run, store_copy, write_config,
)
import test_nursery_development as qa


MODULE = "step_maquinaria_movil"
DATABASE = "LAB_TAREAS"
PORTAL = "https://desarrollo.stepsapp.cl"
SCOPE = TABLES + ("fleet_vehicle", "fleet_vehicle_odometer", "step_hrs_machinery", "step_hrs_machinery_line")
BACKUPS = Path("/srv/odoo-data/managed-ticket-artifacts/steps-maq")
VALIDATION_ROOT = BACKUPS.with_name("maq-validation")


def review(conf, db, user, stage, company_id, *, commit=False, configure=True):
    source = f"""
import json
from odoo import Command

company = env['res.company'].browse({company_id}).exists()
assert company and company.active
operator = env.ref('step_nursery_operations.group_nursery_operator')
fleet = env.ref('fleet.fleet_group_user')
mobile = env.ref('{MODULE}.group_maq_operator')
reviewers = (company.user_ids & operator.users & fleet.users).filtered(lambda user: user.active and not user.share)
assert reviewers, 'No active reviewer already has both Nursery and Fleet access in this company'
if {configure!r}:
    company.step_maq_enabled = True
    mobile.write({{'users': [Command.link(user.id) for user in reviewers - mobile.users]}})
assert company.step_maq_enabled and not env['res.company'].search_count([
    ('id', '!=', company.id), ('step_maq_enabled', '=', True),
])
reviewer = (reviewers & mobile.users)[:1]
assert reviewer, 'No reviewer has Steps MAQ access'
business = env(user=reviewer.id, su=False, context=dict(env.context, allowed_company_ids=company.ids))
menu = business.ref('{MODULE}.menu_steps_maq')
assert menu.id in business['ir.ui.menu']._visible_menu_ids() and menu.action.url == '/steps-maq'
view = business['step.hrs.machinery'].get_view(view_type='form')['arch']
assert all(name in view for name in ('step_maq_workorder_id', 'step_maq_fuel_close', 'step_maq_tank_posted'))
print('MAQ_REVIEW', json.dumps({{'company_id': company.id, 'reviewers': len(reviewers), 'menu': menu.id}}))
env.cr.{'commit' if commit else 'rollback'}()
"""
    log = stage / ("maq-review-live.log" if db == DATABASE else "maq-review-copy.log")
    output = odoo(conf, db, user, qa.ODOO, log, source)
    line, = [line for line in output.splitlines() if line.startswith("MAQ_REVIEW ")]
    return json.loads(line.split(" ", 1)[1])


def install(stage, sha, company_id):
    proof = json.loads((stage / "result.json").read_text())
    assert proof["commit"] == sha and proof["test_count"] >= 3
    checks = proof["browser"]
    assert checks["company_id"] == company_id and checks["release_tool"] == file_hash(Path(__file__))
    preinstalled = modules(DATABASE)
    assert MODULE not in preinstalled and preinstalled == checks["source_modules"]
    original = Path(TARGET["config"])
    assert file_hash(original) == proof["config_sha256"]
    source = stage / "addons" / MODULE
    expected = proof["packages"][MODULE]
    assert expected == package_hash(source) == package_hash(HERE.parents[1] / MODULE)
    version = ast.literal_eval((source / "__manifest__.py").read_text())["version"]
    assert not query(DATABASE, "SELECT name FROM ir_module_module WHERE state IN ('to install','to upgrade','to remove')")
    release = Path("/opt/steps-managed/releases/development") / sha
    release.mkdir(exist_ok=False)
    shutil.copytree(source, release / MODULE, ignore=shutil.ignore_patterns("__pycache__"))
    assert package_hash(release / MODULE) == expected

    BACKUPS.mkdir(mode=0o700, exist_ok=True)
    backup = BACKUPS / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup.mkdir(mode=0o700)
    backup_config = backup / "development.conf"
    shutil.copy2(original, backup_config)
    backup_config.chmod(0o600)
    cfg = config(original)
    service = TARGET["service"]
    user = get_user(service)
    run("systemctl", "stop", service)
    try:
        dump(DATABASE, backup / "development.dump")
        run("pg_restore", "--file=/dev/null", backup / "development.dump")
        store_copy(cfg, DATABASE, backup / "development-filestore")
        rows, passwords, mail = snapshot(DATABASE, tables=SCOPE), credentials(DATABASE), deliveries(DATABASE)
        historical, original_audit = qa.historical_audit(DATABASE, snapshot(DATABASE))
        put_overlay(cfg, release)
        write_config(cfg, original)
        odoo(original, DATABASE, user, qa.ODOO, backup / "upgrade.log",
             args=("-i", MODULE, "--stop-after-init"))
        assert modules(DATABASE) == dict(preinstalled, **{MODULE: version})
        qa.restore_historical_audit(DATABASE, historical, original_audit)
        preserve(DATABASE, rows, passwords, mail, tables=SCOPE)
        report = review(original, DATABASE, user, stage, company_id, commit=True)
        preserve(DATABASE, rows, passwords, mail, tables=SCOPE)
    except Exception:
        if modules(DATABASE) == preinstalled:
            original.write_bytes(backup_config.read_bytes())
        raise
    finally:
        run("systemctl", "start", service)
    report.update(commit=sha, version=version, backup=str(backup), package=expected)
    (stage / "deployed.json").write_text(json.dumps(report) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("qa", "deploy", "verify"))
    parser.add_argument("commit")
    parser.add_argument("--company-id", type=int, required=True)
    args = parser.parse_args()
    assert os.geteuid() == 0 and re.fullmatch(r"[a-f0-9]{40}", args.commit)
    assert (TARGET["database"], TARGET["role"], TARGET["url"]) == (DATABASE, "qa", PORTAL)
    run_id = "mq" + args.commit[:8]
    stage = VALIDATION_ROOT / ("nursery-dev_" + run_id)
    with open("/run/lock/steps-environments.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        assert_idle()
        if args.action == "qa":
            initial = modules(DATABASE)
            assert MODULE not in initial
            assert all(name in initial for name in (
                "step_machinery", "step_machinery_category_cost", "step_nursery_operations",
            ))

            def certify(conf, db, user, folder, _port):
                report = review(conf, db, user, folder, args.company_id)
                assert modules(DATABASE) == initial
                return dict(report, source_modules=initial, release_tool=file_hash(Path(__file__)))

            qa.MODULE = MODULE
            VALIDATION_ROOT.mkdir(mode=0o751, exist_ok=True)
            qa.check(run_id, commit=args.commit, keep_failed_copy=True, review=certify, protected_tables=SCOPE,
                     validation_root=VALIDATION_ROOT)
        elif args.action == "deploy":
            install(stage, args.commit, args.company_id)
        else:
            receipt = json.loads((stage / "deployed.json").read_text())
            assert receipt["company_id"] == args.company_id and modules(DATABASE)[MODULE] == receipt["version"]
            review(Path(TARGET["config"]), DATABASE, get_user(TARGET["service"]), stage, args.company_id,
                   configure=False)
            for name in ("index.html", "app.js", "style.css", "sw.js", "manifest.webmanifest"):
                source = stage / "addons" / MODULE / "static" / "app" / name
                with urlopen(PORTAL + f"/{MODULE}/static/app/" + name, timeout=20) as response:
                    assert response.read() == source.read_bytes(), name
            print("STEPS_MAQ_VERIFIED", json.dumps(receipt), flush=True)


if __name__ == "__main__":
    main()
