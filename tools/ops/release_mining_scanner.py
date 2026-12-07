"""Certify and release the map and scanner on the T288 Community demo."""

import configparser
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sys

from migrate_mining_to_community import (
    COMMUNITY, DROPIN, LIVE, LIVE_CONFIG, PIN, command, config, dump, fingerprint, installed, isolated, same,
)
from provision_mining_logistics import LOCK, MODULE, ODOO_USER, ROOT, SERVICE, pg, run
from release_mining_workspace import source_hash, wait_for_login


HERE = Path(__file__).resolve().parent
OLD, NEW = "18.0.1.2.0", "18.0.1.3.0"
QA_PORT = 8126


def current_filestore():
    settings = configparser.ConfigParser(interpolation=None)
    settings.read(LIVE_CONFIG)
    assert settings["options"]["db_name"] == LIVE
    return Path(settings["options"]["data_dir"]), Path(settings["options"]["data_dir"]) / "filestore" / LIVE


def valid_runtime():
    assert DROPIN.is_file() and str(COMMUNITY / "odoo-bin") in DROPIN.read_text()
    head = run("git", "-C", COMMUNITY, "rev-parse", "HEAD", capture_output=True, text=True)
    assert head.stdout.strip() == PIN
    assert not run("git", "-C", COMMUNITY, "status", "--porcelain", "--untracked-files=no",
                   capture_output=True).stdout


def providers(database, expected, version):
    wanted = dict(expected, **{MODULE: [version, expected[MODULE][1]]})
    assert installed(database) == wanted


def upgrade(stage, cfg, database, unit, log):
    isolated(COMMUNITY, cfg, unit, log, "-d", database, "--no-http",
             "--stop-after-init", "--without-demo=all", "-u", MODULE)


def seed(stage, cfg, database, unit, report, exercise):
    payload = (
        (HERE / "mining_logistics_sample.py").read_text(encoding="utf-8") + "\n"
        + (HERE / "mining_scanner_scenario.py").read_text(encoding="utf-8") + "\n"
        + f"""
assert env.cr.dbname == {database!r}
assert env.ref('base.main_company').name == 'Prototipo minero T288'
assert not env['ir.cron'].search_count([('active','=',True)])
assert not env['ir.mail_server'].search_count([('active','=',True)])
reviewer = env['res.users'].browse(6).exists()
assert reviewer and reviewer.has_group('stock.group_stock_user') and not reviewer.has_group('base.group_system')
mail_before = env['mail.mail'].search_count([])
order, receipt, issue = seed_scanner(env, reviewer, transfer)
assert [x.id for x in seed_scanner(env, reviewer, transfer)] == [order.id, receipt.id, issue.id]
assert env['mail.mail'].search_count([]) == mail_before
view = env['step.mining.workspace'].with_user(reviewer).load_site_map()
assert {{zone['key'] for zone in view['zones']}} == {{'receiving','warehouse','quarantine','workshop'}}
env.cr.commit()
env.registry.signal_changes()
if {exercise}:
    exercise_scanner(env, receipt, issue)
    env.cr.rollback()
    assert all(record.state not in ('done','cancel') for record in [receipt, issue])
print('T288_SCAN ' + json.dumps({{
    'purchase':order.id, 'receipt':receipt.id, 'dispatch':issue.id, 'barcode':EAN,
    'receipt_label':receipt.name, 'dispatch_label':issue.name, 'database':{database!r}, 'version':{NEW!r},
}}))
"""
    )
    log = report.with_suffix(".log")
    isolated(COMMUNITY, cfg, unit, log, "shell", "-d", database, "--no-http",
             "--log-level=error", payload=payload)
    result = next(line.removeprefix("T288_SCAN ") for line in log.read_text().splitlines()
                  if line.startswith("T288_SCAN "))
    report.write_text(result)
    return result


def prepare_addon(stage):
    addon = stage / "addons" / MODULE
    shutil.copytree(HERE.parents[1] / MODULE, addon, ignore=shutil.ignore_patterns("__pycache__"))
    addon.parent.chmod(0o755)
    for path in (addon, *addon.rglob("*")):
        path.chmod(0o755 if path.is_dir() else 0o644)
    return addon


def certify(stage, tag, commit, database, service):
    valid_runtime()
    expected = installed(LIVE)
    assert expected[MODULE][0] == OLD and not any(row[1] == "OEEL-1" for row in expected.values())
    stage.mkdir(mode=0o711)
    stage.chmod(0o711)
    addon = prepare_addon(stage)
    digest = source_hash(addon)
    _, files = current_filestore()
    before = fingerprint(LIVE, files)
    source = stage / "source.dump"
    dump(LIVE, source)
    pg("createdb", "-O", ODOO_USER, database)
    with source.open("rb") as stream:
        pg("pg_restore", "--exit-on-error", "-d", database, stdin=stream)
    data = stage / "qa"
    data.mkdir()
    shutil.chown(data, ODOO_USER, 0)
    qa_files = data / "filestore" / database
    shutil.copytree(files, qa_files)
    run("chown", "-R", f"{ODOO_USER}:{ODOO_USER}", data)
    same(before, fingerprint(database, qa_files))
    qa = data / "odoo.conf"
    addons = f"{addon.parent},{COMMUNITY / 'addons'}"
    config(qa, data, database, QA_PORT, addons)
    upgrade(stage, qa, database, f"t288-upgrade-scan-{tag}", stage / "upgrade-copy.log")
    providers(database, expected, NEW)
    same(before, fingerprint(database, qa_files))
    report = seed(stage, qa, database, f"t288-seed-scan-{tag}", stage / "copy.json", True)
    run("systemd-run", "--unit", service, "--uid", ODOO_USER, "--property", "IPAddressDeny=any",
        "--property", "IPAddressAllow=localhost", *command(COMMUNITY, qa))
    wait_for_login(QA_PORT)
    (stage / "certificate.json").write_text(json.dumps({
        "commit": commit, "digest": digest, "providers": expected, "data": before,
        "config_sha": hashlib.sha256(LIVE_CONFIG.read_bytes()).hexdigest(),
    }))
    print("T288_SCANNER_COPY_READY", stage, report, flush=True)


def publish(stage, tag, commit, database, service):
    valid_runtime()
    proof = json.loads((stage / "certificate.json").read_text())
    browser = json.loads((stage / "browser.json").read_text())
    assert proof["commit"] == commit == browser["commit"] and browser["database"] == database
    assert browser["passed"] and browser["validated"] and browser["camera"]
    assert source_hash(stage / "addons" / MODULE) == proof["digest"]
    assert hashlib.sha256(LIVE_CONFIG.read_bytes()).hexdigest() == proof["config_sha"]
    providers(LIVE, proof["providers"], OLD)
    data, files = current_filestore()
    same(proof["data"], fingerprint(LIVE, files))
    delivery = stage / datetime.now(timezone.utc).strftime("publish-%Y%m%dT%H%M%SZ")
    delivery.mkdir(mode=0o711)
    delivery.chmod(0o711)
    run("systemctl", "stop", SERVICE)
    try:
        same(proof["data"], fingerprint(LIVE, files))
        dump(LIVE, delivery / "before.dump")
        shutil.copytree(files, delivery / "filestore")
        shutil.copy2(LIVE_CONFIG, delivery / "odoo.before.conf")
        candidate = delivery / "odoo.candidate.conf"
        config(candidate, data, LIVE, 8108, f"{stage / 'addons'},{COMMUNITY / 'addons'}")
        try:
            upgrade(stage, candidate, LIVE, f"t288-upgrade-live-scan-{tag}", delivery / "upgrade-live.log")
        finally:
            if installed(LIVE)[MODULE][0] == NEW:
                os.replace(candidate, LIVE_CONFIG)
        providers(LIVE, proof["providers"], NEW)
        same(proof["data"], fingerprint(LIVE, files))
        report = seed(stage, LIVE_CONFIG, LIVE, f"t288-seed-live-scan-{tag}", delivery / "live.json", False)
    finally:
        run("systemctl", "start", SERVICE)
    wait_for_login(8108)
    run("systemctl", "stop", service)
    pg("dropdb", database)
    print("T288_SCANNER_PUBLISHED", delivery, report, flush=True)


def main():
    mode, commit = sys.argv[1:]
    assert os.geteuid() == 0 and os.uname().nodename == "odoo-new"
    assert mode in ("certify", "publish") and re.fullmatch("[0-9a-f]{40}", commit)
    tag = commit[:12]
    stage = ROOT / f"scanner-{tag}"
    database = f"MINERIA_T288_SCAN_{tag.upper()}"
    service = f"odoo18-mineria-scanner-{tag}"
    os.umask(0o077)
    with open(LOCK, "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        operation = certify if mode == "certify" else publish
        operation(stage, tag, commit, database, service)


if __name__ == "__main__":
    main()
