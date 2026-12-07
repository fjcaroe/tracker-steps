"""Certify and publish T289 on the isolated Community service in Development."""

import ast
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
from release_mining_workspace import source_hash, wait_for_login


SOURCE = Path(__file__).resolve().parents[2]
MODULE = "step_mining_operations"
ADDONS = (
    MODULE, "step_mining_logistics", "step_labor_protection", "step_hr",
    "step_agriculture_core", "step_operations_core", "step_labor_operations_core",
    "step_labor_reports", "step_mobilization", "step_machinery", "step_operations_ui",
    "step_dispatch_guide",
)
QA_PORT = 8129


def live_options():
    settings = configparser.ConfigParser(interpolation=None)
    settings.read(LIVE_CONFIG, encoding="utf-8")
    return settings["options"]


def live_filestore():
    return Path(live_options()["data_dir"]) / "filestore" / LIVE


def data_digest(database):
    # Canonical row order also works after restoring the snapshot.
    sql = r"""
BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;
SELECT format(
    'SELECT %L || chr(58) || count(*) || chr(58) ||
        md5(coalesce(string_agg(encoded, chr(44) ORDER BY encoded COLLATE "C"), ''''))
     FROM (SELECT md5(to_jsonb(t)::text) AS encoded FROM %I.%I AS t) AS rows',
    tablename, schemaname, tablename)
FROM pg_tables WHERE schemaname = 'public' AND tablename <> 'bus_bus'
ORDER BY tablename COLLATE "C"
\gexec
COMMIT;
"""
    result = pg("psql", "-XAtq", "-v", "ON_ERROR_STOP=1", database, input=sql,
                text=True, capture_output=True).stdout
    return hashlib.sha256(result.encode()).hexdigest()


def addon_hashes(stage):
    return {name: source_hash(stage / "addons" / name) for name in ADDONS}


def check_installed(original, current):
    assert all(current.get(name) == spec for name, spec in original.items()), "Existing modules changed"
    assert set(ADDONS) <= current.keys() and all(spec[1] != "OEEL-1" for spec in current.values())


def existing_permissions(database):
    return json.loads(query(database, """
        SELECT json_object_agg(user_id, groups) FROM (
            SELECT id AS user_id, coalesce(array_agg(gid ORDER BY gid)
                FILTER (WHERE gid IS NOT NULL), '{}') AS groups
            FROM res_users LEFT JOIN res_groups_users_rel ON uid = id
            WHERE NOT EXISTS (
                SELECT 1 FROM res_groups_users_rel AS roles
                JOIN ir_model_data AS metadata ON metadata.res_id = roles.gid
                WHERE roles.uid = res_users.id AND metadata.model = 'res.groups'
                    AND metadata.module = 'base' AND metadata.name = 'group_system'
            )
            GROUP BY id
        ) AS rights
    """))


def preserve_permissions(stage, cfg, database, qa_unit, baseline):
    # New Odoo applications can grant groups to the default user and to old
    # accounts. Preserve their original rights before setting the review role.
    payload = f"""
from odoo import Command
assert env.cr.dbname == {database!r}
officer = env.ref('hr.group_hr_user')
equipment = env.ref('maintenance.group_equipment_manager')
officer.write({{'implied_ids': [Command.unlink(equipment.id)]}})
for user_id, groups in {baseline!r}.items():
    user = env['res.users'].browse(int(user_id))
    user.write({{'groups_id': [Command.set(groups)]}})
    assert set(user.groups_id.ids) == set(groups), user_id
env.cr.commit()
"""
    isolated(COMMUNITY, cfg, f"{qa_unit}-permissions", stage / "permissions.log",
             "shell", "-d", database, "--no-http", "--log-level=error", payload=payload)



def certify(stage, commit, database, qa_unit):
    original = installed(LIVE)
    mining_module = "step_mining_logistics"
    manifest_source = SOURCE / mining_module / "__manifest__.py"
    mining_version = ast.literal_eval(manifest_source.read_text(encoding="utf-8"))["version"]
    assert MODULE not in original and original[mining_module][0] == mining_version
    current_overlay = next(
        Path(directory.strip()) / mining_module
        for directory in live_options()["addons_path"].split(",")
        if (Path(directory.strip()) / mining_module / "__manifest__.py").is_file()
    )
    assert source_hash(SOURCE / mining_module) == source_hash(current_overlay)
    stage.mkdir(mode=0o711)
    overlay = stage / "addons"
    overlay.mkdir(mode=0o755)
    stage.chmod(0o711)
    overlay.chmod(0o755)
    for name in ADDONS:
        shutil.copytree(SOURCE / name, overlay / name, ignore=shutil.ignore_patterns("__pycache__"))
    for item in overlay.rglob("*"):
        item.chmod(0o755 if item.is_dir() else 0o644)
    before = fingerprint(LIVE, live_filestore())
    source_state = data_digest(LIVE)
    backup = stage / "source.dump"
    dump(LIVE, backup)
    pg("createdb", "-O", ODOO_USER, database)
    with backup.open("rb") as stream:
        pg("pg_restore", "--exit-on-error", "-d", database, stdin=stream)
    assert source_state == data_digest(database)
    directory = stage / "data"
    directory.mkdir(mode=0o700)
    files = directory / "filestore" / database
    shutil.copytree(live_filestore(), files)
    run("chown", "-R", f"{ODOO_USER}:{ODOO_USER}", directory)
    same(before, fingerprint(database, files))
    prior_permissions = existing_permissions(database)
    # The removed Enterprise addons are unavailable in the Community runtime.
    # Their retained catalogue records must not be auto-scheduled on a new install.
    query(database, """
        UPDATE ir_module_module SET auto_install = false
        WHERE license = 'OEEL-1' AND state = 'uninstalled' AND auto_install
    """)

    qa_config = directory / "qa.conf"
    addon_paths = f"{overlay},{COMMUNITY / 'addons'}"
    config(qa_config, directory, database, QA_PORT, addon_paths)
    isolated(COMMUNITY, qa_config, f"{qa_unit}-init", stage / "install.log", "-d", database,
             "--no-http", "--stop-after-init", "--without-demo=all", "-i", MODULE)
    current = installed(database)
    check_installed(original, current)
    assert not query(database, "SELECT name FROM ir_module_module "
                     "WHERE state IN ('to install', 'to upgrade', 'to remove')")
    preserve_permissions(stage, qa_config, database, qa_unit, prior_permissions)
    assert existing_permissions(database) == prior_permissions
    same(before, fingerprint(database, files))
    scenario = Path(__file__).with_name("mining_operations_scenario.py").read_text(encoding="utf-8")
    isolated(COMMUNITY, qa_config, f"{qa_unit}-scenario", stage / "scenario.log", "shell",
             "-d", database, "--no-http", "--log-level=error", payload=scenario)
    marker = "T289_SCENARIO_OK "
    result = next(line.removeprefix(marker) for line in (stage / "scenario.log").read_text().splitlines()
                  if line.startswith(marker))
    (stage / "scenario.json").write_text(result)

    run("systemd-run", "--unit", qa_unit, "--uid", ODOO_USER, "--property", "IPAddressDeny=any",
        "--property", "IPAddressAllow=localhost", *command(COMMUNITY, qa_config))
    wait_for_login(QA_PORT)
    proof = {
        "commit": commit, "addons": addon_hashes(stage), "providers": current,
        "source_state": source_state, "source_config": hashlib.sha256(LIVE_CONFIG.read_bytes()).hexdigest(),
    }
    (stage / "certificate.json").write_text(json.dumps(proof))
    print("T289_COPY_READY", stage, result, flush=True)


def publish(stage, commit, database, qa_unit):
    proof = json.loads((stage / "certificate.json").read_text())
    browser = json.loads((stage / "browser.json").read_text())
    assert proof["commit"] == browser["commit"] == commit and browser["database"] == database
    assert set(browser["screens"]) == {"empleados", "proteccion", "flota", "guia", "epp"}
    assert proof["addons"] == addon_hashes(stage)
    assert proof["source_config"] == hashlib.sha256(LIVE_CONFIG.read_bytes()).hexdigest()
    assert installed(database) == proof["providers"]
    check_installed(installed(LIVE), proof["providers"])

    directory = stage / "data"
    files = directory / "filestore" / database
    archive = f"MINERIA_T289_BEFORE_{commit[:12].upper()}"
    delivery = stage / datetime.now(timezone.utc).strftime("publish-%Y%m%dT%H%M%SZ")
    delivery.mkdir(mode=0o700)
    config_before = delivery / "odoo.before.conf"
    shutil.copy2(LIVE_CONFIG, config_before)
    shutil.chown(config_before, ODOO_USER, 0)
    target_config = directory / "live.conf"
    config(target_config, directory, LIVE, 8108, f"{stage / 'addons'},{COMMUNITY / 'addons'}")
    source_files = live_filestore()
    moved_database = moved_files = moved_config = False
    run("systemctl", "stop", SERVICE, qa_unit)
    try:
        assert data_digest(LIVE) == proof["source_state"], "The source changed after certification"
        dump(LIVE, delivery / "before.dump")
        shutil.copytree(source_files, delivery / "filestore")
        rename_databases(LIVE, archive, database, LIVE)
        moved_database = True
        files.rename(files.with_name(LIVE))
        moved_files = True
        os.replace(target_config, LIVE_CONFIG)
        moved_config = True
        run("systemctl", "start", SERVICE)
        wait_for_login(8108)
        assert proof["providers"] == installed(LIVE)
    except Exception:
        run("systemctl", "stop", SERVICE)
        if moved_config:
            shutil.copy2(config_before, LIVE_CONFIG)
            shutil.chown(LIVE_CONFIG, ODOO_USER, 0)
        if moved_files:
            files.with_name(LIVE).rename(files)
        if moved_database:
            rename_databases(LIVE, database, archive, LIVE)
        run("systemctl", "start", SERVICE)
        raise
    (delivery / "verified.json").write_text(json.dumps({
        "commit": commit, "database": LIVE, "archive": archive, "module": proof["providers"][MODULE],
    }))
    print("T289_PUBLISHED", delivery, flush=True)


def main():
    mode, commit = sys.argv[1:]
    assert os.geteuid() == 0 and os.uname().nodename == "odoo-new"
    assert mode in ("certify", "publish") and re.fullmatch("[0-9a-f]{40}", commit)
    assert run("git", "-C", COMMUNITY, "rev-parse", "HEAD",
               capture_output=True, text=True).stdout.strip() == PIN
    assert not run("git", "-C", COMMUNITY, "status", "--porcelain", "--untracked-files=no",
                   capture_output=True).stdout
    suffix = commit[:12]
    stage = ROOT / f"modules-t289-{suffix}"
    database = f"MINERIA_T289_QA_{suffix.upper()}"
    qa_unit = f"odoo18-mineria-t289-{suffix}"
    os.umask(0o077)
    with open(LOCK, "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if mode == "certify":
            certify(stage, commit, database, qa_unit)
        else:
            publish(stage, commit, database, qa_unit)


if __name__ == "__main__":
    main()
