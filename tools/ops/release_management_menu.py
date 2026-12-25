"""Certify the T383 menu in isolated copies of Desarrollo and Cerro El Plomo."""
import argparse
from datetime import datetime, timezone
import fcntl
import json
import os
import pwd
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
from verify_management_menu_http import exercise

MODULE = "step_management_menu"
VERSION = "18.0.1.0.0"
ROOT = Path("/srv/odoo-data/managed-ticket-artifacts/t383-management-menu")
PREFIX = {"development": "md", "cerro": "mc"}
# Initial copies were certified before the live-session directory fix. The
# package, copy procedure, and HTTP verification tool are identical.
INITIAL_QA_TOOL_SHA256 = "5129a130c1546db9cbba4deeeec2563e166428a3dc432280c333ba7f1867235c"
# The session metadata is now written before saving the session, so a failed
# metadata write cannot leave a temporary session behind. Checks are unchanged.
INITIAL_HTTP_TOOL_SHA256 = "82bbebe11aa3e60f6f0d41473d97b3e14aa15a5349bba11e0c5decb9212c778d"
PROTECTED = TABLES + ("step_management_operational_budget", "step_management_budget_line",
                      "step_management_budget_template", "step_management_budget_group",
                      "step_management_estimation", "account_analytic_account", "account_analytic_plan")


def existing_actions(database):
    return query(database, "SELECT md5(string_agg(id::text||'='||coalesce(action,''),'' ORDER BY id)) FROM ir_ui_menu WHERE id IN (SELECT res_id FROM ir_model_data WHERE model='ir.ui.menu' AND module IN ('step_management_costs','step_management_costs_agriculture','step_budget_design','step_inventory_fruit_tag'))")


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
        assert certified["browser"]["passed"] and certified["test_count"] >= 2
        assert certified["browser"]["tool_sha256"] in (INITIAL_QA_TOOL_SHA256, file_hash(Path(__file__)))
        assert certified["browser"]["http_tool_sha256"] in (INITIAL_HTTP_TOOL_SHA256, file_hash(Path(__file__).with_name("verify_management_menu_http.py")))
    database, service = target["database"], target["service"]
    original = Path(target["config"])
    previous = modules(database)
    assert previous == proof["browser"]["source_modules"] and MODULE not in previous
    assert existing_actions(database) == proof["browser"]["source_menu_actions"]
    assert file_hash(original) == proof["config_sha256"]
    assert not query(database, "SELECT name FROM ir_module_module WHERE state IN ('to install','to upgrade','to remove')")
    assert package == package_hash(stage / "addons" / MODULE)
    release = Path("/opt/steps-managed/releases") / environment / (commit + "-management-menu")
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
        odoo(original, database, user, qa.ODOO, backup / "install.log", args=("-i", MODULE, "--stop-after-init"))
        assert modules(database) == dict(previous, **{MODULE: VERSION})
        assert existing_actions(database) == proof["browser"]["source_menu_actions"]
        qa.restore_historical_audit(database, historical, audit)
        preserve(database, rows, passwords, mail, tables=PROTECTED)
    except Exception:
        if modules(database) == previous:
            original.write_bytes((backup / "odoo.conf").read_bytes())
        raise
    finally:
        run("systemctl", "start", service)
    verify_published(environment, commit, target, backup)


def verify_published(environment, commit, target, backup=None):
    stage = stage_for(environment, commit)
    proof = json.loads((stage / "result.json").read_text())
    assert proof["commit"] == commit and proof["browser"]["passed"]
    if backup is None:
        backup, = stage.glob("publish-*")
    assert file_hash(backup / "odoo.conf") == proof["config_sha256"]
    assert (backup / "original.dump").is_file() and (backup / "install.log").is_file()
    database, service = target["database"], target["service"]
    original = Path(target["config"])
    assert modules(database) == dict(proof["browser"]["source_modules"], **{MODULE: VERSION})
    assert existing_actions(database) == proof["browser"]["source_menu_actions"]
    roots = [Path(path.strip()) for path in config(original)["options"]["addons_path"].split(",")]
    source = next(root / MODULE for root in roots if (root / MODULE / "__manifest__.py").is_file())
    package = package_hash(source)
    assert package == proof["package_sha256"] == package_hash(qa.HERE.parents[1] / MODULE)
    assert subprocess.check_output(["systemctl", "is-active", service], text=True).strip() == "active"
    user = get_user(service)
    # Backup directories remain root-only. Only the short-lived session file
    # and HTTP proof live in this separate group-accessible review directory.
    live_stage = stage / datetime.now(timezone.utc).strftime("live-%Y%m%dT%H%M%SZ")
    live_stage.mkdir(mode=0o750)
    os.chown(live_stage, 0, pwd.getpwnam(user).pw_gid)
    live = exercise(original, database, user, live_stage, target["url"])
    result = {"commit": commit, "version": VERSION, "package_sha256": package,
              "backup": str(backup), "live": live, "live_evidence": str(live_stage)}
    (stage / "published.json").write_text(json.dumps(result))
    print("MANAGEMENT_MENU_PUBLISHED", environment, VERSION, package, flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("environment", choices=tuple(PREFIX))
    parser.add_argument("commit")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--publish", action="store_true")
    action.add_argument("--verify-published", action="store_true")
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
        if args.verify_published:
            verify_published(args.environment, args.commit, target)
            return
        previous = modules(target["database"])
        assert MODULE not in previous
        assert {"step_budget_design", "step_inventory_fruit_tag", "step_agricultural_access"} <= previous.keys()
        old_actions = existing_actions(target["database"])
        qa.MODULE = MODULE
        ROOT.mkdir(mode=0o751, exist_ok=True)

        def verify(conf, db, user, stage, port):
            assert existing_actions(db) == old_actions
            result = exercise(conf, db, user, stage, "http://127.0.0.1:" + str(port), port)
            assert modules(target["database"]) == previous
            return dict(result, source_modules=previous, source_menu_actions=old_actions,
                        tool_sha256=file_hash(Path(__file__)),
                        http_tool_sha256=file_hash(Path(__file__).with_name("verify_management_menu_http.py")))

        qa.check(token, commit=args.commit, review=verify, keep_failed_copy=True,
                 protected_tables=PROTECTED, validation_root=ROOT, target=target)
        print("MANAGEMENT_MENU_QA_OK", args.environment, package_hash(qa.HERE.parents[1] / MODULE), flush=True)


if __name__ == "__main__":
    main()
