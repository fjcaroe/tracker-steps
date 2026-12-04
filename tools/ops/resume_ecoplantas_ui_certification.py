"""Complete a passed EcoPlantas browser review when the private server timed out stopping."""
import fcntl
import json
import os
from pathlib import Path
import pwd
import re
import sys

from manage_ecoplantas_greenhouse import credentials, deliveries, preserve, snapshot
from move_ecoplantas_to_development import (
    HERE, TARGET, config, file_hash, get_user, modules, package_hash, put_overlay, query, run, write_config,
)
from release_ecoplantas_ui import BUSINESS_TABLES, DATABASE, MODULES, REQUIRED_BROWSER, review_session
from test_nursery_development import _neutralize


def resume(commit, payload):
    run_id = "ui" + commit[:8]
    stage = Path("/opt/steps-validation/nursery-dev_" + run_id)
    database = "ECOPLANTAS_DEV_QA_" + run_id
    reference = "ECOPLANTAS_DEV_QA_ref" + commit[:8]
    proof_path = stage / "result.json"
    assert stage.is_dir() and not proof_path.exists() and payload.is_file()
    assert query("postgres", "SELECT count(*) FROM pg_stat_activity WHERE datname='" + database + "'") == "0"
    original_config = Path(TARGET["config"])
    config_digest = file_hash(original_config)
    prepared = config(stage / "copy.conf")
    expected = config(original_config)
    put_overlay(expected, stage / "addons")
    expected["options"].update({"db_name": database, "dbfilter": "^" + database + "$", "db_host": "127.0.0.1",
                                "data_dir": str(stage / "data"), "workers": "0", "max_cron_threads": "0",
                                "list_db": "False", "proxy_mode": "False",
                                "http_interface": "127.0.0.1", "http_port": prepared["options"]["http_port"]})
    assert dict(expected["options"]) == dict(prepared["options"]), "Development config differs from the tested copy"
    names = set(MODULES)
    packages = {name: package_hash(stage / "addons" / name) for name in names}
    assert all(package_hash(HERE.parents[1] / name) == digest for name, digest in packages.items())
    logfile = (stage / "test.log").read_text()
    summary = re.search(r"0 failed, 0 error\(s\) of ([1-9][0-9]*)", logfile)
    assert summary and int(summary.group(1)) >= 14
    line, = [line for line in (stage / "pilot.log").read_text().splitlines() if line.startswith("ECO_PILOT_PROOF ")]
    pilot = json.loads(line.split(" ", 1)[1])
    assert pilot["exercise"]["cycle"]["delivered_net"] == 8500
    browser = json.loads((stage / "browser-proof.json").read_text())
    assert browser["target"] == database and REQUIRED_BROWSER <= set(browser["passed"])
    assert not query(database, "SELECT id FROM ir_cron WHERE active UNION ALL SELECT id FROM ir_mail_server WHERE active")
    user = get_user(TARGET["service"])
    group = pwd.getpwnam(user).pw_gid
    role = prepared["options"]["db_user"]
    compare = stage / "reference"
    compare.mkdir(mode=0o750)
    os.chown(compare, 0, group)
    conf = compare / "baseline.conf"
    conf.touch(mode=0o600)
    prepared["options"].update(db_name=reference, dbfilter="^" + reference + "$")
    write_config(prepared, conf)
    os.chown(conf, 0, group)
    conf.chmod(0o640)
    assert not query("postgres", "SELECT 1 FROM pg_database WHERE datname='" + reference + "'")
    run("sudo", "-u", "postgres", "createdb", "-O", role, reference)
    try:
        query(reference, "CREATE EXTENSION IF NOT EXISTS pg_trgm; CREATE EXTENSION IF NOT EXISTS unaccent;")
        with (stage / "development.dump").open("rb") as stream:
            run("sudo", "-u", "postgres", "pg_restore", "--no-owner", "--no-acl", "--no-comments",
                "--role", role, "-d", reference, stdin=stream)
        query(reference, "UPDATE ir_cron SET active=false; UPDATE ir_mail_server SET active=false;")
        _neutralize(conf, reference, user, compare)
        before = snapshot(reference, tables=BUSINESS_TABLES)
        preserve(database, before, credentials(reference), deliveries(reference), tables=BUSINESS_TABLES)
        assert all(modules(database).get(name) for name in names)
    finally:
        run("sudo", "-u", "postgres", "dropdb", "--if-exists", reference)
        conf.unlink()
    assert file_hash(original_config) == config_digest
    if (stage / "qa-session.json").exists():
        review_session(stage / "copy.conf", database, user, stage,
                       port=int(prepared["options"]["http_port"]), revoke=True)
    proof = {"commit": commit, "test_count": int(summary.group(1)), "packages": packages,
             "pilot": pilot, "browser": browser, "config_sha256": config_digest, "payload_sha256": file_hash(payload)}
    proof["tool_sha256"] = {name: file_hash(HERE / name) for name in (
        "ecoplantas_pilot_data.py", "test_nursery_development.py", "release_ecoplantas_ui.py",
        "run_canonical_fruit_upgrade.py", "preserve_fruit_constraints.py",
    )}
    proof_path.write_text(json.dumps(proof) + "\n")
    proof_path.chmod(0o600)
    run("sudo", "-u", "postgres", "dropdb", "--if-exists", database)
    (stage / "copy.conf").unlink()
    (stage / "development.dump").unlink()
    (stage / "browser-port").unlink(missing_ok=True)
    print("ECOPLANTAS_UI_CERTIFIED", commit, flush=True)


if __name__ == "__main__":
    commit = sys.argv[1]
    assert os.geteuid() == 0 and re.fullmatch("[a-f0-9]{40}", commit)
    assert TARGET["database"] == DATABASE and TARGET["role"] == "qa"
    with open("/run/lock/steps-environments.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        resume(commit, Path(sys.argv[2]))
