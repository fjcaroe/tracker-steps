"""Certify and publish the T290 policy only on the mining Community service."""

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
    COMMUNITY, LIVE, LIVE_CONFIG, PIN, command, config, dump, fingerprint,
    installed, isolated, query, rename_databases, same,
)
from provision_mining_logistics import LOCK, ODOO_USER, ROOT, SERVICE, pg, run
from release_mining_operations import data_digest
from release_mining_workspace import source_hash, wait_for_login


HERE = Path(__file__).resolve().parent
MODULES = ("step_inventory_policy", "step_mining_inventory_policy")
QA_PORT = 8130


def live_options():
    settings = configparser.ConfigParser(interpolation=None)
    settings.read(LIVE_CONFIG, encoding="utf-8")
    return settings["options"]


def cfg_digest():
    return hashlib.sha256(LIVE_CONFIG.read_bytes()).hexdigest()


def modules_digest(overlay):
    return {name: source_hash(overlay / name) for name in MODULES}


def check_versions(before, after):
    assert set(after) == set(before) | set(MODULES), "Unexpected change in installed modules"
    assert all(after[name] == version for name, version in before.items())
    for name in MODULES:
        assert after[name] == ["18.0.1.0.0", "LGPL-3"]
    assert not any(spec[1] == "OEEL-1" for spec in after.values())


def live_files():
    return Path(live_options()["data_dir"]) / "filestore" / LIVE


def backup(stage):
    # Freeze the source state for this backup and reject concurrent changes at cutover.
    source_state = data_digest(LIVE)
    dump(LIVE, stage / "source.dump")
    shutil.copytree(live_files(), stage / "source-files")
    shutil.copy2(LIVE_CONFIG, stage / "odoo.before.conf")
    shutil.chown(stage / "odoo.before.conf", ODOO_USER, 0)
    return source_state


def addon_paths(stage):
    return f"{stage / 'addons'},{live_options()['addons_path']}"


def prepare(stage, backup_dir, database, unit, label, source_state):
    before = installed(LIVE)
    assert "step_mining_logistics" in before and "step_mining_operations" in before
    assert not (set(MODULES) & before.keys())
    assert not any(spec[1] == "OEEL-1" for spec in before.values())

    pg("createdb", "-O", ODOO_USER, database)
    with (backup_dir / "source.dump").open("rb") as stream:
        pg("pg_restore", "--exit-on-error", "-d", database, stdin=stream)
    assert source_state == data_digest(database), "Mining source changed while preparing the copy"
    data = stage / label
    data.mkdir(mode=0o700)
    files = data / "filestore" / database
    shutil.copytree(backup_dir / "source-files", files)
    run("chown", "-R", f"{ODOO_USER}:{ODOO_USER}", data)
    baseline = fingerprint(database, files)
    same(baseline, fingerprint(LIVE, live_files()))

    cfg = data / "candidate.conf"
    config(cfg, data, database, QA_PORT, addon_paths(stage))
    isolated(COMMUNITY, cfg, f"{unit}-install", backup_dir / "install.log",
             "-d", database, "--no-http", "--stop-after-init", "--without-demo=all", "-i", ",".join(MODULES))
    after = installed(database)
    check_versions(before, after)
    assert not query(database, "SELECT name FROM ir_module_module WHERE state IN ('to install','to upgrade','to remove')")
    isolated(COMMUNITY, cfg, f"{unit}-seed", backup_dir / "seed.log", "shell",
             "-d", database, "--no-http", "--log-level=error",
             payload=(HERE / "mining_policy_seed.py").read_text(encoding="utf-8"))
    same(baseline, fingerprint(database, files))
    marker = "T290_EXAMPLES "
    example = next(line.removeprefix(marker) for line in (backup_dir / "seed.log").read_text().splitlines()
                   if line.startswith(marker))
    (backup_dir / "scenario.json").write_text(example, encoding="utf-8")
    return cfg, after, files, json.loads(example)


def certify(stage, commit, database, unit):
    stage.mkdir()
    stage.chmod(0o711)
    overlay = stage / "addons"
    overlay.mkdir()
    overlay.chmod(0o755)
    for module in MODULES:
        shutil.copytree(HERE.parents[1] / module, overlay / module,
                        ignore=shutil.ignore_patterns("__pycache__"))
    for path in overlay.rglob("*"):
        path.chmod(0o755 if path.is_dir() else 0o644)
    original_config = cfg_digest()
    snapshot = backup(stage)
    cfg, versions, _, example = prepare(stage, stage, database, unit, "qa-data", snapshot)
    isolated(COMMUNITY, cfg, f"{unit}-flow", stage / "flow.log", "shell",
             "-d", database, "--no-http", "--log-level=error",
             payload=(HERE / "mining_policy_flow.py").read_text(encoding="utf-8"))
    assert "T290_FLOW_OK 12" in (stage / "flow.log").read_text(encoding="utf-8")
    assert not query(database, "SELECT id FROM product_product WHERE default_code='QA-T290'")

    run("systemd-run", "--unit", unit, "--uid", ODOO_USER, "--property", "IPAddressDeny=any",
        "--property", "IPAddressAllow=localhost", *command(COMMUNITY, cfg))
    wait_for_login(QA_PORT)
    proof = {
        "commit": commit, "addons": modules_digest(overlay), "versions": versions, "examples": example["examples"],
        "source_config": original_config, "qa_snapshot": snapshot,
    }
    (stage / "certificate.json").write_text(json.dumps(proof))
    print("T290_COPY_READY", stage, flush=True)


def publish(stage, commit, database, unit):
    proof = json.loads((stage / "certificate.json").read_text())
    browser = json.loads((stage / "browser.json").read_text())
    assert proof["commit"] == browser["commit"] == commit and browser["database"] == database
    assert browser["passed"] and browser["widths"] == [1440, 390]
    assert proof["addons"] == modules_digest(stage / "addons")
    assert proof["source_config"] == cfg_digest(), "Source configuration changed since QA"
    check_versions(installed(LIVE), proof["versions"])

    cutover = datetime.now(timezone.utc)
    delivery = stage / cutover.strftime("publish-%Y%m%dT%H%M%SZ")
    delivery.mkdir(mode=0o700)
    next_db = database.replace("_QA_", "_NEXT_") + cutover.strftime("_%H%M%S")
    archive = database.replace("_QA_", "_BEFORE_")
    old_config = delivery / "odoo.before.conf"
    snapshot = backup(delivery)
    _, versions, files, example = prepare(stage, delivery, next_db, unit, delivery.name + "-data", snapshot)
    assert proof["versions"] == versions and proof["examples"] == example["examples"]
    new_config = files.parents[1] / "live.conf"
    config(new_config, files.parents[1], LIVE, 8108, addon_paths(stage))

    moved_db = moved_files = moved_config = False
    run("systemctl", "stop", SERVICE, unit)
    try:
        assert snapshot == data_digest(LIVE), "Source changed after the publication backup"
        assert proof["source_config"] == cfg_digest(), "Source configuration changed before cutover"
        same(fingerprint(next_db, files), fingerprint(LIVE, live_files()))
        rename_databases(LIVE, archive, next_db, LIVE)
        moved_db = True
        files.rename(files.with_name(LIVE))
        moved_files = True
        os.replace(new_config, LIVE_CONFIG)
        moved_config = True
        run("systemctl", "start", SERVICE)
        wait_for_login(8108)
        assert installed(LIVE) == versions
    except Exception:
        run("systemctl", "stop", SERVICE)
        if moved_config:
            shutil.copy2(old_config, LIVE_CONFIG)
            shutil.chown(LIVE_CONFIG, ODOO_USER, 0)
        if moved_files:
            files.with_name(LIVE).rename(files)
        if moved_db:
            rename_databases(LIVE, next_db, archive, LIVE)
        run("systemctl", "start", SERVICE)
        raise
    (delivery / "verified.json").write_text(json.dumps({"commit": commit, "archive": archive, "versions": versions}))
    print("T290_PUBLISHED", delivery, flush=True)


def main():
    mode, commit = sys.argv[1:]
    assert os.geteuid() == 0 and os.uname().nodename == "odoo-new"
    assert mode in ("certify", "publish") and re.fullmatch("[0-9a-f]{40}", commit)
    assert run("git", "-C", COMMUNITY, "rev-parse", "HEAD",
               capture_output=True, text=True).stdout.strip() == PIN
    assert not run("git", "-C", COMMUNITY, "status", "--porcelain", "--untracked-files=no",
                   capture_output=True).stdout
    assert str(COMMUNITY / "odoo-bin") in run("systemctl", "show", "-p", "ExecStart", SERVICE,
                                             capture_output=True, text=True).stdout
    suffix = commit[:12]
    stage = ROOT / f"policy-t290-{suffix}"
    database = f"MINERIA_T290_QA_{suffix.upper()}"
    unit = f"odoo18-mineria-t290-{suffix}"
    os.umask(0o077)
    with open(LOCK, "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if mode == "certify":
            certify(stage, commit, database, unit)
        else:
            publish(stage, commit, database, unit)


if __name__ == "__main__":
    main()
