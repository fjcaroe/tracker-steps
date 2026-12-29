"""Test an immutable nursery package on a neutralized, isolated Desarrollo copy."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import pwd
import re
import shutil
import socket
import subprocess

from manage_ecoplantas_greenhouse import TABLES, credentials, deliveries, preserve, snapshot
from move_ecoplantas_to_development import (
    HERE, TARGET, config, dump, file_hash, get_user, odoo, package_hash, private_db,
    put_overlay, query, run, write_config,
)

MODULE = "step_nursery_operations"
ODOO = "/opt/odoo18/odoo-bin"
CANONICAL_UPGRADE = str(HERE / "run_canonical_fruit_upgrade.py")
AUDIT_REFRESH_TABLES = ("purchase_order", "sale_order", "sale_order_line", "stock_quant", "stock_lot", "step_nursery_plan", "step_nursery_sales_program", "step_nursery_sales_program_line")


def historical_audit(database, rows):
    """Capture audit stamps refreshed by stored field recomputations during upgrades."""
    metadata = dict(rows)
    audit = {}
    for table in AUDIT_REFRESH_TABLES:
        if table not in rows:
            continue
        info = rows[table]
        metadata[table] = dict(info, columns=[column for column in info["columns"]
                                             if column not in ("write_uid", "write_date")])
        audit[table] = query(database, f"""
            SELECT coalesce(json_agg(json_build_array(id, write_uid, write_date)), '[]')
            FROM {table} WHERE id <= {info['max_id']}
        """)
    return snapshot(database, metadata, tables=tuple(metadata)), audit


def restore_historical_audit(database, business, audit):
    """Restore cache-refresh stamps after confirming no original business value moved."""
    actual = snapshot(database, business, tables=tuple(business))
    assert actual == business, "Changed existing business fields: " + ", ".join(
        table for table in business if business[table] != actual[table]
    )
    statements = ["BEGIN;"]
    for table in audit:
        assert table in AUDIT_REFRESH_TABLES
        expected = json.dumps(json.loads(audit[table]), separators=(",", ":"))
        assert "'" not in expected
        statements.append(f"""
            WITH previous AS (
                SELECT (entry->>0)::integer AS id, (entry->>1)::integer AS write_uid,
                       (entry->>2)::timestamp AS write_date
                FROM jsonb_array_elements('{expected}'::jsonb) AS entries(entry)
            )
            UPDATE {table} AS original
            SET write_uid=previous.write_uid, write_date=previous.write_date
            FROM previous WHERE original.id=previous.id
            AND (original.write_uid, original.write_date) IS DISTINCT FROM (previous.write_uid, previous.write_date);
        """)
    statements.append("COMMIT;")
    subprocess.run(["sudo", "-u", "postgres", "psql", "-Xq", "-v", "ON_ERROR_STOP=1", "-d", database],
                   input="\n".join(statements), text=True, check=True, stdout=subprocess.DEVNULL)


def check(run_id, pilot_file=None, commit=None, keep_failed_copy=False, *, upgrade_modules=(), review=None,
          protected_tables=TABLES, validation_root=Path("/opt/steps-validation"), expected_snapshot=None, target=None,
          install_modules=()):
    assert os.geteuid() == 0
    assert re.fullmatch(r"[a-z0-9_]{1,16}", run_id)
    target = target or TARGET
    assert (target["database"], target["role"]) in (
        ("LAB_TAREAS", "qa"), ("SyS", "production"), ("CERRO_EL_PLOMO", "production"))
    assert not query(target["database"], "SELECT name FROM ir_module_module WHERE state IN ('to install','to remove','to upgrade')")
    repo = HERE.parents[1]
    stage = validation_root / ("nursery-dev_" + run_id)
    db = "ECOPLANTAS_DEV_QA_" + run_id
    assert not query("postgres", "SELECT 1 FROM pg_database WHERE datname=%s" % ("'" + db + "'"))
    os_user = get_user(target["service"])
    user = pwd.getpwnam(os_user)
    stage.mkdir(mode=0o750)
    os.chown(stage, 0, user.pw_gid)
    assert not (upgrade_modules and install_modules)
    names = upgrade_modules or install_modules or (MODULE,)
    identities = {name: package_hash(repo / name) for name in names}
    identity = identities[MODULE]
    stage_addons = stage / "addons"
    for name, digest in identities.items():
        shutil.copytree(repo / name, stage_addons / name, ignore=shutil.ignore_patterns("__pycache__"))
        assert package_hash(stage_addons / name) == digest
    source_config = Path(target["config"])
    source_hash = file_hash(source_config)
    cfg = config(source_config)
    # A private copy must send logs to its own captured command output.
    cfg["options"].pop("logfile", None)
    data = stage / "data"
    data.mkdir(mode=0o700)
    from move_ecoplantas_to_development import store_copy
    store_copy(cfg, target["database"], data / "filestore" / db)
    for path in (data, *data.rglob("*")):
        os.chown(path, user.pw_uid, user.pw_gid)
    role = cfg["options"]["db_user"]
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        private_port = listener.getsockname()[1]
    cfg["options"].update({"db_name": db, "dbfilter": "^" + db + "$", "db_host": "127.0.0.1",
                           "data_dir": str(data), "workers": "0", "max_cron_threads": "0",
                           "list_db": "False", "proxy_mode": "False",
                           "http_interface": "127.0.0.1", "http_port": str(private_port)})
    put_overlay(cfg, stage_addons)
    conf = stage / "copy.conf"
    write_config(cfg, conf)
    os.chown(conf, 0, user.pw_gid)
    conf.chmod(0o640)
    dump(target["database"], stage / "development.dump")
    copy_passed = False
    with private_db(db, role, stage):
        run("sudo", "-u", "postgres", "createdb", "-O", role, db)
        try:
            query(db, "CREATE EXTENSION IF NOT EXISTS pg_trgm; CREATE EXTENSION IF NOT EXISTS unaccent;")
            with (stage / "development.dump").open("rb") as stream:
                run("sudo", "-u", "postgres", "pg_restore", "--no-owner", "--no-acl", "--no-comments",
                    "--role", role, "-d", db, stdin=stream)
            query(db, "UPDATE ir_cron SET active=false; UPDATE ir_mail_server SET active=false;")
            _neutralize(conf, db, os_user, stage)
            query(db, "UPDATE ir_cron SET active=false; UPDATE ir_mail_server SET active=false;")
            uuid = "SELECT value FROM ir_config_parameter WHERE key='database.uuid'"
            assert query(db, uuid) != query(target["database"], uuid)
            rows, passwords, mail = snapshot(db, tables=protected_tables), credentials(db), deliveries(db)
            business, audit = historical_audit(db, rows)
            if expected_snapshot:
                rows, business = expected_snapshot(db, rows), expected_snapshot(db, business)
            install = ",".join(upgrade_modules or install_modules) if (upgrade_modules or install_modules) else MODULE + (",mrp_mps,sale_margin" if pilot_file else "")
            odoo(conf, db, os_user, CANONICAL_UPGRADE if upgrade_modules else ODOO, stage / "test.log",
                 args=("-u" if upgrade_modules else "-i", install, "--test-tags", "/" + MODULE, "--stop-after-init"))
            logfile = (stage / "test.log").read_text()
            result = re.search(r"0 failed, 0 error\(s\) of ([1-9][0-9]*)", logfile)
            assert result, str(stage / "test.log")
            # Installation can introduce an active native cron even though the
            # copy was neutralized before installation.
            query(db, "UPDATE ir_cron SET active=false; UPDATE ir_mail_server SET active=false;")
            assert not query(db, "SELECT id FROM ir_cron WHERE active UNION ALL SELECT id FROM ir_mail_server WHERE active")
            restore_historical_audit(db, business, audit)
            preserve(db, rows, passwords, mail, tables=protected_tables)
            pilot = run_pilot(conf, db, os_user, stage, pilot_file, exercise=True) if pilot_file else None
            browser = review(conf, db, os_user, stage, private_port) if review else None
            preserve(db, rows, passwords, mail, tables=protected_tables)
            copy_passed = True
        finally:
            if copy_passed or not keep_failed_copy:
                run("sudo", "-u", "postgres", "dropdb", "--if-exists", db)
                (stage / "development.dump").unlink()
                conf.unlink()
            else:
                print(f"NURSERY_DIAGNOSTIC_COPY_RETAINED {db}", flush=True)
    assert file_hash(source_config) == source_hash
    proof = {"package_sha256": identity, "test_count": int(result.group(1)), "database": "development copy" if target == TARGET else target["database"] + " copy"}
    if pilot_file or review:
        assert commit and re.fullmatch("[a-f0-9]{40}", commit) and run_id[2:] == commit[:8]
        proof.update(config_sha256=source_hash, commit=commit)
        proof["tool_sha256"] = {name: file_hash(HERE / name) for name in (
            "ecoplantas_pilot_data.py", "test_nursery_development.py", "deploy_ecoplantas_pilot.py",
        )}
    if pilot_file:
        proof.update(pilot=pilot, payload_sha256=file_hash(pilot_file))
    if review:
        proof.update(packages=identities, browser=browser)
        proof["tool_sha256"].update({name: file_hash(HERE / name)
                                    for name in ("release_ecoplantas_ui.py", "check_ecoplantas_nursery_ui.cjs",
                                                 "run_canonical_fruit_upgrade.py", "preserve_fruit_constraints.py")})
    (stage / "result.json").write_text(json.dumps(proof) + "\n")
    print("NURSERY_QA_OK " + json.dumps(proof), flush=True)


def run_pilot(conf, db, os_user, stage, pilot_file, *, exercise, binary=ODOO):
    payload = pilot_file.read_text(encoding="utf-8-sig")
    code = (HERE / "ecoplantas_pilot_data.py").read_text(encoding="utf-8")
    code += f"""
import json
spec = json.loads({payload!r})
company, = env['res.company'].search([('name', '=', 'EcoPlantas'), ('active', '=', True)])
result = load_pilot(env, spec, company.id)
repeat = load_pilot(env, spec, company.id)
assert repeat['records'] == result['records'] and not repeat['created']
result['views'] = verify_pilot(env, spec, company.id, result)
env.cr.commit()
"""
    if exercise:
        code += "result['exercise'] = exercise_pilot(env, spec, company.id, result)\n"
        code += "env.cr.rollback()\n"
    code += "print('ECO_PILOT_PROOF '+json.dumps(result))\n"
    output = odoo(conf, db, os_user, binary, stage / "pilot.log", code)
    line, = [line for line in output.splitlines() if line.startswith("ECO_PILOT_PROOF ")]
    return json.loads(line.split(" ", 1)[1])


def _neutralize(conf, db, user, stage):
    log = stage / "neutralize.log"
    with log.open("w") as stream:
        subprocess.run(["sudo", "-u", user, "/usr/bin/python3.10", ODOO, "neutralize",
                        "-c", str(conf), "-d", db], stdout=stream, stderr=subprocess.STDOUT,
                       check=True, cwd="/tmp")
    odoo(conf, db, user, ODOO, stage / "copy_identity.log",
         "env['ir.config_parameter'].init(force=True)\nenv.cr.commit()\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_id")
    parser.add_argument("--pilot-file", type=Path)
    parser.add_argument("--commit")
    parser.add_argument("--keep-failed-copy", action="store_true")
    arguments = parser.parse_args()
    with open("/run/lock/steps-environments.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        check(arguments.run_id, arguments.pilot_file, arguments.commit, arguments.keep_failed_copy)
