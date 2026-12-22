"""Certify and publish the EcoPlantas interface in its Desarrollo database."""
import argparse
import ast
import fcntl
from functools import partial
import json
import os
from pathlib import Path
import pwd
import re
import shutil
import signal
import subprocess
import time
from datetime import datetime, timezone
from urllib.request import urlopen

from deploy_ecoplantas_pilot import assert_idle
from manage_ecoplantas_greenhouse import TABLES, credentials, deliveries, preserve, snapshot
from move_ecoplantas_to_development import (
    HERE, TARGET, config, dump, file_hash, get_user, modules, odoo, package_hash, put_overlay,
    query, run, store_copy, write_config,
)
from test_nursery_development import CANONICAL_UPGRADE, MODULE, ODOO, check, historical_audit, restore_historical_audit

MODULES = ("step_ecoplantas_greenhouse", MODULE)
DATABASE = "LAB_TAREAS"
PORTAL = "https://desarrollo.stepsapp.cl"
BUSINESS_TABLES = TABLES + ("step_nursery_plan", "step_nursery_cycle", "step_nursery_slot", "step_nursery_tray_loan")
REQUIRED_BROWSER = {"icons", "overview", "form", "search", "occupancy", "loans", "stock", "greenhouse", "mobile"}


def review_session(conf, db, user, stage, *, port=None, revoke=False, cycle_form=False):
    secret = stage / ("qa-session.json" if port else "live-session.json")
    if not revoke:
        account = pwd.getpwnam(user)
        with secret.open("x"):
            secret.chmod(0o600)
        os.chown(secret, account.pw_uid, account.pw_gid)
    source = f"""
import json
from pathlib import Path
from odoo import http

file = Path({str(secret)!r})
if {revoke!r}:
    if file.stat().st_size:
        session = http.root.session_store.get(json.loads(file.read_text())["session_id"])
        if session.get("db") == env.cr.dbname:
            http.root.session_store.delete(session)
else:
    company = env.ref("steps_nursery_pilot.plan_MRP10000").company_id
    if not {cycle_form!r}:
        assert company.name == "EcoPlantas"
    greenhouse = env.ref("step_ecoplantas_greenhouse.group_greenhouse")
    group = "group_nursery_manager" if {cycle_form!r} else "group_nursery_operator"
    operator = env.ref("step_nursery_operations." + group)
    reviewer = (greenhouse.users & operator.users).filtered(
        lambda u: u.active and not u.share and company in u.company_ids
    )[:1]
    assert reviewer
    business = env(user=reviewer.id, su=False, context=dict(env.context, allowed_company_ids=company.ids))
    assert business.company == company
    if not {cycle_form!r}:
        assert business["step.nursery.plan"].get_nursery_overview()["plans"] > 0
        assert business["res.company"].get_steps_greenhouse_dashboard()["can_open_nursery"]
        for code in ("step_ecoplantas_greenhouse.menu_greenhouse", "step_nursery_operations.menu_nursery_root"):
            menu = business.ref(code)
            assert menu.id in business["ir.ui.menu"]._visible_menu_ids()
            assert menu.web_icon.endswith("static/description/icon.png") and menu.web_icon_data
    path = "/odoo/action-%s?cids=%s" % (business.ref("step_nursery_operations.action_nursery_plan").id, company.id)
    cycle_path = None
    if {cycle_form!r}:
        cycle_menu = business.ref("step_nursery_operations.menu_nursery_cycle")
        assert cycle_menu.id in business["ir.ui.menu"]._visible_menu_ids()
        cycle_path = "/odoo/action-%s?cids=%s" % (cycle_menu.action.id, company.id)
    session = http.root.session_store.new()
    session.update({{"db": env.cr.dbname, "uid": reviewer.id, "login": reviewer.login,
        "context": dict(reviewer.with_user(reviewer).context_get(), allowed_company_ids=company.ids),
        "session_token": reviewer._compute_session_token(session.sid)}})
    http.root.session_store.save(session)
    file.write_text(json.dumps({{"session_id": session.sid, "company": company.id, "database": env.cr.dbname,
                                "origin": {"http://127.0.0.1:" + str(port) if port else PORTAL!r}, "path": path,
                                "cycle_path": cycle_path}}))
env.cr.rollback()
"""
    action = "revoke" if revoke else "session"
    odoo(conf, db, user, ODOO, stage / (secret.stem + "-" + action + ".log"), source)
    if revoke:
        secret.unlink()


def browse_copy(conf, db, user, stage, port, *, cycle_form=False):
    review_session(conf, db, user, stage, port=port, cycle_form=cycle_form)
    browser_proof = stage / "browser-proof.json"
    ready = stage / "browser-port"
    # Increasing the time limit leaves enough room for the first asset compilation.
    with (stage / "browser-server.log").open("w") as log:
        server = subprocess.Popen(["sudo", "-u", user, "/usr/bin/python3.10", ODOO, "-c", str(conf), "-d", db],
                                  stdout=log, stderr=subprocess.STDOUT, cwd="/tmp", start_new_session=True)
        try:
            ready.write_text(str(port))
            print("NURSERY_BROWSER_READY", port, flush=True)
            for _ in range(180):
                assert server.poll() is None, "QA browser server exited"
                if browser_proof.is_file():
                    proof = json.loads(browser_proof.read_text())
                    required = {"cycle_stage"} if cycle_form else REQUIRED_BROWSER
                    assert proof["target"] == db and required <= set(proof["passed"])
                    return proof
                time.sleep(5)
            raise TimeoutError("Browser verification was not received")
        finally:
            try:
                if server.poll() is None:
                    os.killpg(server.pid, signal.SIGTERM)
                    try:
                        server.wait(timeout=15)
                    except subprocess.TimeoutExpired:
                        os.killpg(server.pid, signal.SIGKILL)
                        server.wait(timeout=10)
            finally:
                review_session(conf, db, user, stage, port=port, revoke=True)
                ready.unlink(missing_ok=True)


def assert_versions(database, source, release_modules=MODULES, *, install_modules=()):
    current = modules(database)
    if install_modules:
        assert database == DATABASE and install_modules == ("step_helpdesk_followup",)
        assert "helpdesk" in current and not set(install_modules).intersection(current)
        assert not set(install_modules).intersection(release_modules)
    desired = {name: ast.literal_eval((source / name / "__manifest__.py").read_text())["version"]
               for name in (*release_modules, *install_modules)}
    version_tuple = lambda value: tuple(map(int, value.split(".")))
    assert all(version_tuple(current[name]) < version_tuple(desired[name]) for name in release_modules)
    return current, desired


def deploy(stage, commit, release_modules=MODULES, protected_tables=BUSINESS_TABLES, *, install_modules=(),
           review_checks=None, backup_root=Path("/opt/steps_backups"), minimum_tests=14, expected_snapshot=None):
    proof = json.loads((stage / "result.json").read_text())
    assert proof["commit"] == commit and proof["test_count"] >= minimum_tests
    required = REQUIRED_BROWSER
    if review_checks is not None:
        required = review_checks
        assert modules(TARGET["database"]) == proof["browser"]["source_modules"]
    elif release_modules == (MODULE,):
        required = {"cycle_stage"}
    else:
        assert proof["pilot"]["exercise"]["cycle"]["delivered_net"] == 8500
    assert required <= set(proof["browser"]["passed"])
    hashes = proof["packages"]
    assert set(hashes) == set(release_modules) | set(install_modules)
    for name, digest in hashes.items():
        assert package_hash(HERE.parents[1] / name) == digest == package_hash(stage / "addons" / name)
    for name, digest in proof["tool_sha256"].items():
        assert file_hash(HERE / name) == digest
    conf = Path(TARGET["config"])
    assert file_hash(conf) == proof["config_sha256"], "Development configuration changed after QA"
    db, service = TARGET["database"], TARGET["service"]
    assert not query(db, "SELECT name FROM ir_module_module WHERE state IN ('to install','to remove','to upgrade')")
    assert_idle()
    installed, expected = assert_versions(db, stage / "addons", release_modules, install_modules=install_modules)
    release = Path("/opt/steps-managed/releases/development") / commit
    assert not release.exists()
    shutil.copytree(stage / "addons", release, ignore=shutil.ignore_patterns("__pycache__"))
    assert all(package_hash(release / name) == digest for name, digest in hashes.items())
    cfg = config(conf)
    user = get_user(service)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup = backup_root / ("ecoplantas-ui-" + stamp)
    backup.mkdir(mode=0o700)
    shutil.copy2(conf, backup / "development.conf")
    (backup / "development.conf").chmod(0o600)
    run("systemctl", "stop", service)
    try:
        dump(db, backup / "development.dump")
        run("pg_restore", "--file=/dev/null", backup / "development.dump")
        store_copy(cfg, db, backup / "development-filestore")
        rows, passwords, mail = snapshot(db, tables=protected_tables), credentials(db), deliveries(db)
        business, audit = historical_audit(db, rows)
        if expected_snapshot:
            rows, business = expected_snapshot(db, rows), expected_snapshot(db, business)
        put_overlay(cfg, release)
        write_config(cfg, conf)
        extra = ("-i", ",".join(install_modules)) if install_modules else ()
        odoo(conf, db, user, CANONICAL_UPGRADE, backup / "upgrade.log",
             args=("-u", ",".join(release_modules), *extra, "--stop-after-init"))
        assert modules(db) == dict(installed, **expected)
        restore_historical_audit(db, business, audit)
        preserve(db, rows, passwords, mail, tables=protected_tables)
    except Exception:
        if modules(db) == installed:
            conf.write_bytes((backup / "development.conf").read_bytes())
        raise
    finally:
        run("systemctl", "start", service)
    for attempt in range(10):
        try:
            with urlopen(PORTAL + "/web/login?db=" + db, timeout=10) as response:
                assert response.status == 200 and b"password" in response.read()
            break
        except OSError:
            if attempt == 9:
                raise
            time.sleep(5)
    receipt = {"commit": commit, "versions": expected, "backup": str(backup)}
    (stage / "deployed.json").write_text(json.dumps(receipt) + "\n")
    print("ECOPLANTAS_UI_DEPLOYED", json.dumps(receipt), flush=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("operation", choices=("qa", "deploy", "session", "revoke"))
    cli.add_argument("commit")
    cli.add_argument("--pilot-file", type=Path)
    cli.add_argument("--nursery-only", action="store_true", help="Release only the nursery cycle form package")
    args = cli.parse_args()
    assert os.geteuid() == 0 and re.fullmatch("[a-f0-9]{40}", args.commit)
    assert TARGET["database"] == DATABASE and TARGET["role"] == "qa" and TARGET["url"] == PORTAL
    run_id = "ui" + args.commit[:8]
    stage = Path("/opt/steps-validation/nursery-dev_" + run_id)
    release_modules = (MODULE,) if args.nursery_only else MODULES
    protected_tables = BUSINESS_TABLES + (("mrp_routing_workcenter",) if args.nursery_only else ())
    with open("/run/lock/steps-environments.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if args.operation == "qa":
            assert args.nursery_only or (args.pilot_file and args.pilot_file.is_file())
            assert_versions(DATABASE, HERE.parents[1], release_modules)
            review = partial(browse_copy, cycle_form=args.nursery_only)
            check(run_id, args.pilot_file, args.commit, True, upgrade_modules=release_modules, review=review,
                  protected_tables=protected_tables)
        elif args.operation == "deploy":
            deploy(stage, args.commit, release_modules, protected_tables)
        else:
            assert (stage / "deployed.json").is_file()
            review_session(Path(TARGET["config"]), DATABASE, get_user(TARGET["service"]), stage,
                           revoke=args.operation == "revoke", cycle_form=args.nursery_only)
