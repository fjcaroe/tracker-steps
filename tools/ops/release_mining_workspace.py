"""Certify and publish the T288 workspace only on the isolated Development service."""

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
import time
from urllib.error import URLError
from urllib.request import urlopen

from provision_mining_logistics import (
    DATABASES, LOCK, MODULE, ODOO_USER, PG, ROOT, SERVICE, odoo_command, owned_dir, pg, run,
)


HERE = Path(__file__).resolve().parent
LIVE_DB = DATABASES["publish"]
LIVE_CONFIG = ROOT / "publish/odoo.conf"
PREVIOUS = "18.0.1.0.0"
VERSION = "18.0.1.1.0"
QA_PORT = 8121


def source_hash(addon):
    digest = hashlib.sha256()
    for path in sorted(addon.rglob("*")):
        if path.is_file() and "__pycache__" not in path.parts:
            digest.update(path.relative_to(addon).as_posix().encode() + b"\0")
            digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def capture(database, sql):
    return pg("psql", "-XAt", "-v", "ON_ERROR_STOP=1", database, "-c", sql,
              capture_output=True, text=True).stdout.strip()


def db_version(database):
    return capture(database, "SELECT latest_version FROM ir_module_module "
                   "WHERE name='step_mining_logistics' AND state='installed'")


def business_state():
    return capture(LIVE_DB, """
        SELECT md5(string_agg(source || ':' || fingerprint, ',' ORDER BY source))
        FROM (
            SELECT 'purchase' source, md5(coalesce(string_agg(to_jsonb(x)::text, ',' ORDER BY id), '')) fingerprint FROM purchase_order x
            UNION ALL SELECT 'purchase_line', md5(coalesce(string_agg(to_jsonb(x)::text, ',' ORDER BY id), '')) FROM purchase_order_line x
            UNION ALL SELECT 'picking', md5(coalesce(string_agg(to_jsonb(x)::text, ',' ORDER BY id), '')) FROM stock_picking x
            UNION ALL SELECT 'move', md5(coalesce(string_agg(to_jsonb(x)::text, ',' ORDER BY id), '')) FROM stock_move x
            UNION ALL SELECT 'move_line', md5(coalesce(string_agg(to_jsonb(x)::text, ',' ORDER BY id), '')) FROM stock_move_line x
            UNION ALL SELECT 'quant', md5(coalesce(string_agg(to_jsonb(x)::text, ',' ORDER BY id), '')) FROM stock_quant x
            UNION ALL SELECT 'request', md5(coalesce(string_agg(to_jsonb(x)::text, ',' ORDER BY id), '')) FROM maintenance_request x
            UNION ALL SELECT 'kind', md5(coalesce(string_agg(to_jsonb(x)::text, ',' ORDER BY id), '')) FROM stock_picking_type x
            UNION ALL SELECT 'equipment', md5(coalesce(string_agg(to_jsonb(x)::text, ',' ORDER BY id), '')) FROM maintenance_equipment x
        ) state
    """)


def backup_database(path):
    with path.open("xb") as output:
        pg("pg_dump", "-Fc", LIVE_DB, stdout=output)
    with path.open("rb") as source:
        run(PG / "pg_restore", "-f", "/dev/null", stdin=source)


def config_with_addon(stage, path, **overrides):
    config = configparser.ConfigParser(interpolation=None)
    config.read(LIVE_CONFIG)
    config["options"].update(addons_path=f"{stage / 'addons'},/opt/odoo18/addons", **overrides)
    with path.open("x", encoding="utf-8") as stream:
        config.write(stream)
    shutil.chown(path, ODOO_USER, 0)


def upgrade(config, database, log):
    assert db_version(database) == PREVIOUS
    with log.open("xb") as output:
        run("runuser", "-u", ODOO_USER, "--", *odoo_command(config), "-d", database,
            "--no-http", "--stop-after-init", "--without-demo=all", "-u", MODULE,
            stdout=output, stderr=output)
    assert db_version(database) == VERSION


def seed(config, database, report, exercise):
    command = odoo_command(config)
    payload = (
        (HERE / "mining_logistics_sample.py").read_text(encoding="utf-8") + "\n"
        + (HERE / "mining_workspace_scenario.py").read_text(encoding="utf-8") + "\n"
        + f"""
assert env.cr.dbname == {database!r}
assert env.ref('base.main_company').name == 'Prototipo minero T288'
reviewer = env['res.users'].browse(6).exists()
assert reviewer and reviewer.active and not reviewer.has_group('base.group_system')
assert not env['ir.cron'].search_count([('active', '=', True)])
assert not env['ir.mail_server'].search_count([('active', '=', True)])
mail_before = env['mail.mail'].search_count([])
ids = seed_workspace(env, reviewer, transfer, complete, exercise={exercise})
assert seed_workspace(env, reviewer, transfer, complete, exercise=False) == ids
assert env['mail.mail'].search_count([]) == mail_before
menus = env['ir.ui.menu'].with_user(reviewer)._visible_menu_ids()
assert all(env.ref('step_mining_logistics.menu_mining_' + menu).id in menus
           for menu in ('workspace', 'purchase', 'inventory', 'requests', 'equipment'))
actions = {{
    'workspace': env.ref('step_mining_logistics.action_mining_workspace').id,
    'purchase': env.ref('purchase.purchase_rfq').id,
    'inventory': env.ref('stock.stock_picking_type_action').id,
    'picking': env.ref('stock.action_picking_tree_all').id,
    'request': env.ref('maintenance.hr_equipment_request_action').id,
    'equipment': env.ref('maintenance.hr_equipment_action').id,
}}
ids['equipment'] = env['maintenance.request'].browse(ids['request']).equipment_id.id
env.cr.commit()
env.registry.signal_changes()
print('WORKSPACE ' + json.dumps({{'records': ids, 'actions': actions, 'version': {VERSION!r}}}))
"""
    )
    with report.with_suffix(".log").open("xb") as log:
        result = run("runuser", "-u", ODOO_USER, "--", *command[:2], "shell", *command[2:],
                     "-d", database, "--no-http", "--log-level=error", input=payload,
                     stdout=log, stderr=log, text=True)
    assert result.returncode == 0
    match = next(line.removeprefix("WORKSPACE ") for line in report.with_suffix(".log").read_text().splitlines()
                 if line.startswith("WORKSPACE "))
    report.write_text(match)


def wait_for_login(port):
    for _ in range(40):
        try:
            with urlopen(f"http://127.0.0.1:{port}/web/login", timeout=20) as response:
                if b'name="password"' in response.read():
                    return
        except (URLError, TimeoutError):
            time.sleep(1)
    raise RuntimeError("El inicio de sesión de Odoo no respondió")


def certify(stage, commit, database, service):
    assert db_version(LIVE_DB) == PREVIOUS
    stage.mkdir()
    stage.chmod(0o711)
    addon = stage / "addons" / MODULE
    shutil.copytree(HERE.parents[1] / MODULE, addon, ignore=shutil.ignore_patterns("__pycache__"))
    addon.parent.chmod(0o755)
    for path in (addon, *addon.rglob("*")):
        path.chmod(0o755 if path.is_dir() else 0o644)
    digest = source_hash(addon)
    before = business_state()
    snapshot = stage / "certification-source.dump"
    backup_database(snapshot)
    pg("createdb", "-O", ODOO_USER, database)
    with snapshot.open("rb") as source:
        pg("pg_restore", "--exit-on-error", "-d", database, stdin=source)
    assert before == business_state()
    data = stage / "qa"
    owned_dir(data, ODOO_USER)
    filestore = data / "filestore" / database
    shutil.copytree(ROOT / "publish/filestore" / LIVE_DB, filestore)
    run("chown", "-R", f"{ODOO_USER}:{ODOO_USER}", data)
    qa_config = data / "odoo.conf"
    config_with_addon(stage, qa_config, db_name=database, dbfilter=f"^{database}$",
                      data_dir=str(data), http_port=str(QA_PORT))
    upgrade(qa_config, database, stage / "upgrade-copy.log")
    seed(qa_config, database, stage / "copy.json", exercise=True)
    run("systemd-run", "--unit", service, "--uid", ODOO_USER, "--property", "IPAddressDeny=any",
        "--property", "IPAddressAllow=localhost", *odoo_command(qa_config))
    wait_for_login(QA_PORT)
    (stage / "certificate.json").write_text(json.dumps({
        "commit": commit, "sha256": digest, "source_state": before,
        "old_config_sha256": hashlib.sha256(LIVE_CONFIG.read_bytes()).hexdigest(),
    }))
    print("T288_WORKSPACE_COPY_READY", stage, (stage / "copy.json").read_text(), flush=True)


def publish(stage, commit, database, service):
    proof = json.loads((stage / "certificate.json").read_text())
    browser = json.loads((stage / "browser.json").read_text())
    assert proof["commit"] == commit == browser["commit"]
    assert browser["qa_database"] == database and browser["passed"]
    assert proof["sha256"] == source_hash(stage / "addons" / MODULE)
    assert proof["old_config_sha256"] == hashlib.sha256(LIVE_CONFIG.read_bytes()).hexdigest()
    assert db_version(LIVE_DB) == PREVIOUS and business_state() == proof["source_state"]
    delivery = stage / datetime.now(timezone.utc).strftime("publish-%Y%m%dT%H%M%SZ")
    delivery.mkdir()
    delivery.chmod(0o711)
    run("systemctl", "stop", SERVICE)
    try:
        assert business_state() == proof["source_state"]
        backup_database(delivery / "before.dump")
        shutil.copytree(ROOT / "publish/filestore" / LIVE_DB, delivery / "filestore")
        shutil.copy2(LIVE_CONFIG, delivery / "odoo.before.conf")
        new_config = delivery / "odoo.candidate.conf"
        config_with_addon(stage, new_config)
        # Keep the installed module paired with its addon directory once the upgrade commits.
        try:
            upgrade(new_config, LIVE_DB, delivery / "upgrade-live.log")
        finally:
            if db_version(LIVE_DB) == VERSION:
                os.replace(new_config, LIVE_CONFIG)
        seed(LIVE_CONFIG, LIVE_DB, delivery / "live.json", exercise=False)
    finally:
        run("systemctl", "start", SERVICE)
    wait_for_login(8108)
    run("systemctl", "stop", service)
    pg("dropdb", database)
    print("T288_WORKSPACE_PUBLISHED", delivery, (delivery / "live.json").read_text(), flush=True)


def main():
    mode, commit = sys.argv[1:]
    assert os.geteuid() == 0 and os.uname().nodename == "odoo-new"
    assert mode in ("certify", "publish") and re.fullmatch("[0-9a-f]{40}", commit)
    suffix = commit[:12]
    stage = ROOT / f"workspace-{suffix}"
    database = f"MINERIA_T288_WS_{suffix.upper()}"
    service = f"odoo18-mineria-workspace-{suffix}"
    os.umask(0o077)
    with open(LOCK, "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if mode == "certify":
            certify(stage, commit, database, service)
        else:
            publish(stage, commit, database, service)


if __name__ == "__main__":
    main()
