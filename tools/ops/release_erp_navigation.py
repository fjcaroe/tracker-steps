"""Certify the T382 home navigation in a private Desarrollo copy, then publish it."""
import argparse
from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path
import pwd
import re
import shutil
import signal
import subprocess
import time

from deploy_ecoplantas_pilot import assert_idle
from manage_ecoplantas_greenhouse import TABLES, credentials, deliveries, preserve, snapshot
from move_ecoplantas_to_development import (
    HERE, TARGET, config, dump, file_hash, get_user, modules, odoo, package_hash,
    put_overlay, query, run, store_copy, write_config,
)
import test_nursery_development as qa

MODULE = "step_erp_navigation"
DATABASE = "LAB_TAREAS"
PORTAL = "https://desarrollo.stepsapp.cl"
OLD_VERSION = "18.0.1.0.0"
VERSION = "18.0.1.1.0"
ROOT = Path("/srv/odoo-data/managed-ticket-artifacts/t382-erp-navigation")
PROFILES = {1: "agriculture", 527: "greenhouse"}
CHECKS = {"agriculture", "native_menu", "responsive", "persistent_switcher", "home_return"}


def configure(conf, db, user, stage):
    script = f"""
profiles = {PROFILES!r}
assert env['res.company'].browse(1).name == 'Agrícola Steps App'
assert env['res.company'].browse(527).name == 'Viveros Agroplant SpA'
for company_id, profile in profiles.items():
    env['res.company'].browse(company_id).steps_erp_profile = profile
assert env['res.company'].browse(1).steps_erp_profile == 'agriculture'
assert env['res.company'].browse(527).steps_erp_profile == 'greenhouse'
env.cr.commit()
"""
    odoo(conf, db, user, qa.ODOO, stage / "profiles.log", script)


def verify_profiles(conf, db, user, stage):
    script = f"""
from lxml import etree
profiles = {PROFILES!r}
reviewer = env['res.users'].browse(6)
assert reviewer.active and reviewer.has_group('base.group_system')
for company_id, profile in profiles.items():
    assert env['res.company'].browse(company_id).steps_erp_profile == profile
view = env['res.company'].with_user(reviewer).get_view(env.ref('base.view_company_form').id, 'form')
assert etree.fromstring(view['arch']).xpath('//field[@name="steps_erp_profile"]')
assert env['ir.module.module'].search([('name','=',{MODULE!r})]).latest_version == {VERSION!r}
env.cr.rollback()
print('ERP_PROFILE_FORM_OK')
"""
    log = stage / "profile-form.log"
    odoo(conf, db, user, qa.ODOO, log, script)
    assert "ERP_PROFILE_FORM_OK" in log.read_text()
    return file_hash(log)


def session(conf, db, user, stage, *, port=None, revoke=False):
    secret = stage / ("qa-session.json" if port else "live-session.json")
    if not revoke:
        account = pwd.getpwnam(user)
        with secret.open("x"):
            secret.chmod(0o600)
        os.chown(secret, account.pw_uid, account.pw_gid)
    script = f"""
import json
from pathlib import Path
from odoo import http
file = Path({str(secret)!r})
if {revoke!r}:
    if file.stat().st_size:
        current = http.root.session_store.get(json.loads(file.read_text())['session_id'])
        if current.get('db') == env.cr.dbname:
            http.root.session_store.delete(current)
else:
    reviewer = env['res.users'].browse(6)
    assert reviewer.active and not reviewer.share and reviewer.has_group('base.group_system')
    assert set({list(PROFILES)!r}) <= set(reviewer.company_ids.ids)
    current = http.root.session_store.new()
    current.update({{'db': env.cr.dbname, 'uid': reviewer.id, 'login': reviewer.login,
                    'context': dict(reviewer.with_user(reviewer).context_get(), allowed_company_ids=[1]),
                    'session_token': reviewer._compute_session_token(current.sid)}})
    http.root.session_store.save(current)
    file.write_text(json.dumps({{'session_id': current.sid, 'target': env.cr.dbname,
                                 'origin': {'http://127.0.0.1:' + str(port) if port else PORTAL!r}}}))
env.cr.rollback()
"""
    odoo(conf, db, user, qa.ODOO, stage / (secret.stem + ('-revoke' if revoke else '-create') + '.log'), script)
    if revoke:
        secret.unlink()


def browse_copy(conf, db, user, stage, port):
    configure(conf, db, user, stage)
    form = verify_profiles(conf, db, user, stage)
    session(conf, db, user, stage, port=port)
    proof = stage / "browser-proof.json"
    ready = stage / "browser-port"
    with (stage / "browser-server.log").open("w") as log:
        server = subprocess.Popen(["sudo", "-u", user, "/usr/bin/python3.10", qa.ODOO,
                                   "-c", str(conf), "-d", db], stdout=log,
                                  stderr=subprocess.STDOUT, cwd="/tmp", start_new_session=True)
        try:
            ready.write_text(str(port))
            print("ERP_NAVIGATION_BROWSER_READY", port, flush=True)
            for _ in range(300):
                assert server.poll() is None, "Copy webserver exited"
                if proof.is_file():
                    result = json.loads(proof.read_text())
                    assert result["target"] == db and CHECKS <= set(result["passed"])
                    return dict(result, profile_form_sha256=form)
                time.sleep(5)
            raise TimeoutError("Browser proof missing")
        finally:
            if server.poll() is None:
                os.killpg(server.pid, signal.SIGTERM)
                try:
                    server.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    os.killpg(server.pid, signal.SIGKILL)
                    server.wait(timeout=10)
            session(conf, db, user, stage, port=port, revoke=True)
            ready.unlink(missing_ok=True)


def publish(stage, commit):
    proof = json.loads((stage / "result.json").read_text())
    original = Path(TARGET["config"])
    previous = modules(DATABASE)
    assert proof["commit"] == commit and proof["test_count"] >= 2
    assert CHECKS <= set(proof["browser"]["passed"])
    assert proof["browser"]["profile_form_sha256"]
    assert previous == proof["browser"]["source_modules"] and previous.get(MODULE) == OLD_VERSION
    assert proof["browser"]["release_tool"] == file_hash(Path(__file__))
    assert file_hash(original) == proof["config_sha256"]
    assert not query(DATABASE, "SELECT name FROM ir_module_module WHERE state IN ('to install','to upgrade','to remove')")
    source = stage / "addons" / MODULE
    assert package_hash(source) == proof["packages"][MODULE] == package_hash(HERE.parents[1] / MODULE)
    release = Path("/opt/steps-managed/releases/development") / (commit + "-erp-navigation")
    shutil.copytree(stage / "addons", release, ignore=shutil.ignore_patterns("__pycache__"))
    assert package_hash(release / MODULE) == package_hash(source)
    backup = stage / datetime.now(timezone.utc).strftime("publish-%Y%m%dT%H%M%SZ")
    backup.mkdir(mode=0o700)
    shutil.copy2(original, backup / "development.conf")
    cfg = config(original)
    service = TARGET["service"]
    user = get_user(service)
    run("systemctl", "stop", service)
    try:
        dump(DATABASE, backup / "development.dump")
        run("pg_restore", "--file=/dev/null", backup / "development.dump")
        store_copy(cfg, DATABASE, backup / "filestore")
        rows, passwords, mail = snapshot(DATABASE), credentials(DATABASE), deliveries(DATABASE)
        historical, audit = qa.historical_audit(DATABASE, rows)
        put_overlay(cfg, release)
        write_config(cfg, original)
        odoo(original, DATABASE, user, qa.ODOO, backup / "upgrade.log",
             args=("-u", MODULE, "--stop-after-init"))
        assert modules(DATABASE) == dict(previous, **{MODULE: VERSION})
        qa.restore_historical_audit(DATABASE, historical, audit)
        preserve(DATABASE, rows, passwords, mail)
        verify_profiles(original, DATABASE, user, backup)
    except Exception:
        if modules(DATABASE) == previous:
            original.write_bytes((backup / "development.conf").read_bytes())
        raise
    finally:
        run("systemctl", "start", service)
    (stage / "published.json").write_text(json.dumps({"commit": commit, "version": VERSION,
                                                        "backup": str(backup), "profiles": PROFILES}))
    print("ERP_NAVIGATION_PUBLISHED", stage, flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("qa", "publish", "session", "revoke"))
    parser.add_argument("commit")
    args = parser.parse_args()
    assert os.geteuid() == 0 and re.fullmatch(r"[a-f0-9]{40}", args.commit)
    assert (TARGET["database"], TARGET["role"], TARGET["url"]) == (DATABASE, "qa", PORTAL)
    token = "er" + args.commit[:8]
    stage = ROOT / ("nursery-dev_" + token)
    with open("/run/lock/steps-environments.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        assert_idle()
        if args.action == "qa":
            initial = modules(DATABASE)
            assert initial.get(MODULE) == OLD_VERSION and "web_enterprise" in initial
            qa.MODULE = MODULE
            ROOT.mkdir(mode=0o751, exist_ok=True)

            def review(conf, db, user, folder, port):
                proof = browse_copy(conf, db, user, folder, port)
                assert modules(DATABASE) == initial
                return dict(proof, source_modules=initial, release_tool=file_hash(Path(__file__)))

            qa.check(token, commit=args.commit, review=review, validation_root=ROOT,
                     upgrade_modules=(MODULE,))
        elif args.action == "publish":
            publish(stage, args.commit)
        else:
            assert modules(DATABASE)[MODULE] == VERSION
            session(Path(TARGET["config"]), DATABASE, get_user(TARGET["service"]), stage,
                    revoke=args.action == "revoke")


if __name__ == "__main__":
    main()
