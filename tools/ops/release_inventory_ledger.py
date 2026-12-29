"""Certify and publish the inventory ledger and the nursery contact statement."""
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
from verify_inventory_ledger_http import exercise


MODULE = "step_stock_inventory_ledger"
BRIDGE = "step_nursery_inventory_ledger"
VERSION = "18.0.1.1.1"
ROOT = Path("/srv/odoo-data/managed-ticket-artifacts/t388-inventory-ledger")
PREFIX = {"development": "ld", "cerro": "lc"}
APPS = {"development": (MODULE, BRIDGE), "cerro": (MODULE,)}
PROTECTED = TABLES + ("stock_warehouse", "stock_location", "stock_picking_type", "stock_valuation_layer")
REPO = Path(__file__).resolve().parents[2]


def existing_actions(database):
    return query(database, """SELECT md5(string_agg(id::text||'='||coalesce(action,''),'' ORDER BY id))
        FROM ir_ui_menu WHERE id IN (SELECT res_id FROM ir_model_data WHERE model='ir.ui.menu'
        AND module IN ('stock','stock_account','step_nursery_operations'))""")


def stage_for(environment, commit):
    return ROOT / ("nursery-dev_" + PREFIX[environment] + commit[:8])


def identity(environment):
    return {module: package_hash(REPO / module) for module in APPS[environment]}


def certified(environment, commit, upgrade=False):
    stage = stage_for(environment, commit)
    doc = json.loads((stage / "result.json").read_text())
    assert doc["commit"] == commit and doc["packages"] == identity(environment)
    assert doc["test_count"] >= 3 and doc["browser"]["passed"]
    assert doc["browser"].get("upgrade", False) == upgrade
    if upgrade:
        assert doc["test_count"] >= 5 and doc["browser"]["statement"]["products"] > 0
    assert doc["browser"]["tool_sha256"] == file_hash(Path(__file__))
    assert doc["browser"]["http_tool_sha256"] == file_hash(Path(__file__).with_name("verify_inventory_ledger_http.py"))
    assert doc["browser"]["qa_tool_sha256"] == file_hash(Path(qa.__file__))
    assert doc["database"] in ("development copy", "LAB_TAREAS copy", "CERRO_EL_PLOMO copy")
    for name, digest in doc["packages"].items():
        assert package_hash(stage / "addons" / name) == digest
    return doc


def check_source(environment, previous, upgrade):
    candidates = APPS[environment]
    if upgrade:
        assert environment == "development", "T391 is authorized in Desarrollo"
        assert set(candidates) <= previous.keys()
        assert all(tuple(map(int, previous[name].split("."))) < tuple(map(int, VERSION.split(".")))
                   for name in candidates), "Reject an equal or newer installed version"
    else:
        assert not set(candidates) & previous.keys()


def publish(environment, commit, target, upgrade=False):
    if upgrade:
        proof = certified(environment, commit, True)
    else:
        proofs = {name: certified(name, commit) for name in APPS}
        assert proofs["development"]["packages"][MODULE] == proofs["cerro"]["packages"][MODULE]
        proof = proofs[environment]
    stage = stage_for(environment, commit)
    database, service = target["database"], target["service"]
    original = Path(target["config"])
    previous = modules(database)
    assert previous == proof["browser"]["source_modules"]
    check_source(environment, previous, upgrade)
    assert existing_actions(database) == proof["browser"]["source_menu_actions"]
    assert file_hash(original) == proof["config_sha256"]
    assert not query(database, "SELECT name FROM ir_module_module WHERE state IN ('to install','to upgrade','to remove')")
    release = Path("/opt/steps-managed/releases") / environment / (commit + "-inventory-ledger")
    shutil.copytree(stage / "addons", release, ignore=shutil.ignore_patterns("__pycache__"))
    for module, digest in proof["packages"].items():
        assert package_hash(release / module) == digest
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
        # The ledger is read-only; installing it must preserve the source records.
        put_overlay(cfg, release)
        write_config(cfg, original)
        odoo(original, database, user, qa.CANONICAL_UPGRADE if upgrade else qa.ODOO, backup / "install.log",
             args=("-u" if upgrade else "-i", ",".join(APPS[environment]), "--stop-after-init"))
        assert modules(database) == dict(previous, **dict.fromkeys(APPS[environment], VERSION))
        assert existing_actions(database) == proof["browser"]["source_menu_actions"]
        preserve(database, rows, passwords, mail, tables=PROTECTED)
    except Exception:
        if modules(database) == previous:
            original.write_bytes((backup / "odoo.conf").read_bytes())
        raise
    finally:
        run("systemctl", "start", service)
    verify_published(environment, commit, target, backup, upgrade=upgrade)


def verify_published(environment, commit, target, backup=None, *, upgrade=False):
    proof = certified(environment, commit, upgrade)
    stage = stage_for(environment, commit)
    if backup is None:
        backup, = stage.glob("publish-*")
    assert file_hash(backup / "odoo.conf") == proof["config_sha256"]
    assert (backup / "original.dump").is_file() and (backup / "install.log").is_file()
    database, service = target["database"], target["service"]
    original = Path(target["config"])
    assert modules(database) == dict(proof["browser"]["source_modules"], **dict.fromkeys(APPS[environment], VERSION))
    assert existing_actions(database) == proof["browser"]["source_menu_actions"]
    roots = [Path(path.strip()) for path in config(original)["options"]["addons_path"].split(",")]
    for module, digest in proof["packages"].items():
        source = next(root / module for root in roots if (root / module / "__manifest__.py").is_file())
        assert package_hash(source) == digest
    assert subprocess.check_output(["systemctl", "is-active", service], text=True).strip() == "active"
    user = get_user(service)
    live_stage = stage / datetime.now(timezone.utc).strftime("live-%Y%m%dT%H%M%SZ")
    live_stage.mkdir(mode=0o750)
    os.chown(live_stage, 0, pwd.getpwnam(user).pw_gid)
    live = exercise(original, database, user, live_stage, target["url"])
    result = {"commit": commit, "version": VERSION, "packages": proof["packages"],
              "backup": str(backup), "live": live, "live_evidence": str(live_stage)}
    (stage / "published.json").write_text(json.dumps(result))
    print("INVENTORY_LEDGER_PUBLISHED", environment, json.dumps(result), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("environment", choices=tuple(APPS))
    parser.add_argument("commit")
    parser.add_argument("--upgrade", action="store_true", help="Upgrade both installed modules for T391 in Desarrollo")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--publish", action="store_true")
    action.add_argument("--verify-published", action="store_true")
    args = parser.parse_args()
    if args.upgrade and args.environment != "development":
        parser.error("--upgrade is authorized for T391 in Desarrollo")
    assert os.geteuid() == 0 and re.fullmatch(r"[a-f0-9]{40}", args.commit)
    assert subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=REPO, text=True).strip() == args.commit
    target = REGISTRY["environments"][args.environment]
    token = PREFIX[args.environment] + args.commit[:8]
    with open("/run/lock/steps-environments.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        assert_idle()
        if args.publish:
            if args.environment == "cerro":
                assert (stage_for("development", args.commit) / "published.json").is_file()
            publish(args.environment, args.commit, target, args.upgrade)
            return
        if args.verify_published:
            verify_published(args.environment, args.commit, target, upgrade=args.upgrade)
            return
        previous = modules(target["database"])
        check_source(args.environment, previous, args.upgrade)
        assert {"stock", "stock_account"} <= previous.keys()
        if BRIDGE in APPS[args.environment]:
            assert "step_nursery_operations" in previous
        old_actions = existing_actions(target["database"])
        qa.MODULE = MODULE
        ROOT.mkdir(mode=0o751, exist_ok=True)

        def verify(conf, db, user, stage, port):
            assert existing_actions(db) == old_actions
            result = exercise(conf, db, user, stage, "http://127.0.0.1:" + str(port), port)
            assert modules(target["database"]) == previous
            if args.upgrade:
                assert result["statement"]["products"] > 0
            return dict(result, source_modules=previous, source_menu_actions=old_actions, upgrade=args.upgrade,
                        tool_sha256=file_hash(Path(__file__)),
                        http_tool_sha256=file_hash(Path(__file__).with_name("verify_inventory_ledger_http.py")),
                        qa_tool_sha256=file_hash(Path(qa.__file__)))

        qa.check(token, commit=args.commit, review=verify, keep_failed_copy=True,
                 protected_tables=PROTECTED, validation_root=ROOT, target=target,
                 upgrade_modules=APPS[args.environment] if args.upgrade else (),
                 install_modules=() if args.upgrade else APPS[args.environment])
        print("INVENTORY_LEDGER_QA_OK", args.environment, identity(args.environment), flush=True)


if __name__ == "__main__":
    main()
