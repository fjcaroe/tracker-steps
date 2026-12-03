"""Publish the exact certified EcoPlantas evaluation in its Desarrollo company."""
import argparse
import ast
from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import time
import urllib.error
import urllib.request

from manage_ecoplantas_greenhouse import credentials, deliveries, preserve, snapshot
from move_ecoplantas_to_development import (
    TARGET, config, dump, file_hash, get_user, modules, odoo,
    package_hash, put_overlay, query, run, store_copy, write_config,
)
from test_nursery_development import HERE, MODULE, ODOO, historical_audit, restore_historical_audit, run_pilot

NATIVE = ("mrp_mps", "sale_margin")


def assert_idle():
    for entry in Path("/proc").glob("[0-9]*/cmdline"):
        try:
            args = entry.read_bytes().decode(errors="replace").split("\x00")
        except OSError:
            continue
        if any(Path(arg).name == "odoo-bin" for arg in args):
            assert not any(arg in ("-u", "-i", "--update", "--init") or
                           arg.startswith(("--update=", "--init=")) for arg in args), "Concurrent Odoo upgrade"


def deploy(run_id, commit, payload):
    assert TARGET["database"] == "LAB_TAREAS" and TARGET["role"] == "qa"
    assert TARGET["url"] == "https://desarrollo.stepsapp.cl"
    stage = Path("/opt/steps-validation/nursery-dev_" + run_id)
    proof = json.loads((stage / "result.json").read_text())
    sources = HERE.parents[1] / MODULE
    assert package_hash(sources) == proof["package_sha256"] == package_hash(stage / "addons" / MODULE)
    assert file_hash(payload) == proof["payload_sha256"]
    for name, digest in proof["tool_sha256"].items():
        assert file_hash(HERE / name) == digest
    assert proof["commit"] == commit
    assert proof["pilot"]["exercise"]["cycle"]["delivered_net"] == 8500
    assert proof["pilot"]["exercise"]["cycle"]["workorder_quality_checks"] == 4
    assert proof["pilot"]["exercise"]["custody"]["pending"] == 7
    assert proof["test_count"] >= 14 and proof["pilot"]["exercise"]["MRP50000"]["chamber_batches"] >= 3

    database, service = TARGET["database"], TARGET["service"]
    conf = Path(TARGET["config"])
    assert file_hash(conf) == proof["config_sha256"], "Development configuration changed after QA"
    current = config(conf)
    assert current["options"]["db_name"] == database
    assert not query(database, "SELECT name FROM ir_module_module WHERE state IN ('to install','to remove','to upgrade')")
    version = ast.literal_eval((sources / "__manifest__.py").read_text())["version"]
    installed = modules(database)
    assert MODULE not in installed, "This entry point is for the first pilot release"
    assert_idle()
    release = Path("/opt/steps-managed/releases/development") / commit
    assert not release.exists()
    shutil.copytree(stage / "addons", release, ignore=shutil.ignore_patterns("__pycache__"))
    assert package_hash(release / MODULE) == proof["package_sha256"]
    user = get_user(service)

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup = Path("/opt/steps_backups") / ("ecoplantas-pilot-" + stamp)
    backup.mkdir(mode=0o700)
    shutil.copy2(conf, backup / "development.conf")
    (backup / "development.conf").chmod(0o600)
    run("systemctl", "stop", service)
    try:
        dump(database, backup / "development.dump")
        run("pg_restore", "--list", backup / "development.dump", stdout=subprocess.DEVNULL)
        store_copy(current, database, backup / "development-filestore")
        before, users, mail = snapshot(database), credentials(database), deliveries(database)
        business, audit = historical_audit(database, before)
        cron_ids = [int(value) for value in query(database, "SELECT id FROM ir_cron ORDER BY id").splitlines()]
        assert cron_ids
        put_overlay(current, release)
        write_config(current, conf)
        new_modules = [name for name in (*NATIVE, MODULE) if name not in installed]
        odoo(conf, database, user, ODOO, backup / "modules.log",
             args=("-i", ",".join(new_modules), "--stop-after-init"))
        old_crons = ",".join(str(key) for key in cron_ids)
        query(database, "UPDATE ir_cron SET active=false WHERE id NOT IN (" + old_crons + ") AND active")
        used = modules(database)
        assert used[MODULE] == version and all(used.get(key) == value for key, value in installed.items())
        restore_historical_audit(database, business, audit)
        preserve(database, before, users, mail)
        result = run_pilot(conf, database, user, backup, payload, exercise=False)
        preserve(database, before, users, mail)
    except Exception:
        if MODULE not in modules(database):
            conf.write_bytes((backup / "development.conf").read_bytes())
        raise
    finally:
        run("systemctl", "start", service)
    for attempt in range(12):
        try:
            with urllib.request.urlopen(TARGET["url"] + "/web/login?db=" + database, timeout=10) as response:
                assert response.status == 200 and b"password" in response.read()
            break
        except (urllib.error.URLError, TimeoutError):
            if attempt == 11:
                raise
            time.sleep(5)
    assert not run_pilot(conf, database, user, backup, payload, exercise=False)["created"]
    deployed = {"commit": commit, "version": version, "backup": str(backup), **result}
    receipt = stage / "deployed.json"
    receipt.write_text(json.dumps(deployed, ensure_ascii=False) + "\n")
    receipt.chmod(0o600)
    print("ECOPLANTAS_PILOT_DEPLOYED " + json.dumps(deployed), flush=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("run_id")
    cli.add_argument("commit")
    cli.add_argument("payload", type=Path)
    args = cli.parse_args()
    assert os.geteuid() == 0 and re.fullmatch(r"ep[a-f0-9]{8}", args.run_id)
    assert re.fullmatch(r"[a-f0-9]{40}", args.commit) and args.commit.startswith(args.run_id[2:])
    with open("/run/lock/steps-environments.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        deploy(args.run_id, args.commit, args.payload)
