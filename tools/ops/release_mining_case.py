"""Certify and publish a module on the isolated Steps Mining Community service."""
import argparse
import ast
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil

from migrate_mining_to_community import (
    COMMUNITY, LIVE, LIVE_CONFIG, PIN, config, installed, isolated, query, rename_databases,
)
from provision_mining_logistics import LOCK, ODOO_USER, ROOT, SERVICE, pg, run
from release_mining_operations import data_digest
from release_mining_policy import backup, cfg_digest, live_options
from release_mining_workspace import source_hash, wait_for_login

HERE = Path(__file__).resolve().parent
CASES = {
    "T292": ("step_employee_stock_loan", "mining_employee_loan", 8137),
    "T293": ("step_mining_audit", "mining_bodega_audit", 8138),
    "T296": ("step_machinery_dashboard", "mining_machinery_dashboard", 8139),
    "T300": ("step_machinery_category_cost", "machinery_category_cost", 8140),
}

PACKAGE_CASES = {"T296", "T300"}


def verify_category_data(database):
    tables = ("fleet_vehicle_model_category", "fleet_vehicle", "type_service_machinery",
              "monthly_consumption_line", "monthly_radio_line", "step_hrs_machinery", "step_hrs_machinery_line")
    for table in tables:
        row = "to_jsonb(r)"
        if table == "fleet_vehicle_model_category":
            row += "-ARRAY['step_fuel_product_id','step_fuel_liters_per_hour','step_fuel_unit_cost','step_standard_monthly_hours']"
        sql = f"SELECT md5(coalesce(jsonb_agg({row} ORDER BY id)::text, '[]')) FROM {table} r"
        assert query(database, sql) == query(LIVE, sql), f"The category cost installation changed {table}"


def prepare(stage, work, module, scenario, database, port, snapshot):
    before = installed(LIVE)
    candidate = ast.literal_eval((stage / "addons" / module / "__manifest__.py").read_text(encoding="utf-8"))["version"]
    upgrading = module in before
    if module == "step_machinery_category_cost":
        assert "step_machinery" in before
        pending = query(LIVE, "SELECT name || '|' || license || '|' || state FROM ir_module_module "
                             "WHERE state IN ('to upgrade','to install','to remove') ORDER BY name")
        roots = [COMMUNITY / "addons", COMMUNITY / "odoo" / "addons", stage / "addons"]
        roots += [Path(path.strip()) for path in live_options()["addons_path"].split(",")]
        for item in pending.splitlines():
            name, license_name, state = item.split("|")
            assert (license_name, state) == ("OEEL-1", "to install"), f"Pending module operation: {name}"
            assert not any((root / name / "__manifest__.py").is_file() for root in roots), name
    if upgrading:
        assert module in {CASES[case][0] for case in PACKAGE_CASES}
        assert tuple(map(int, candidate.split("."))) > tuple(map(int, before[module][0].split(".")))
    assert all(info[1] != "OEEL-1" for info in before.values())
    pg("createdb", "-O", ODOO_USER, database)
    with (work / "source.dump").open("rb") as stream:
        pg("pg_restore", "--exit-on-error", "-d", database, stdin=stream)
    assert data_digest(database) == snapshot, "The backup and certified snapshot differ"
    data = work / "data"
    data.mkdir(mode=0o700)
    files = data / "filestore" / database
    shutil.copytree(work / "source-files", files)
    run("chown", "-R", f"{ODOO_USER}:{ODOO_USER}", data)
    cfg = data / "case.conf"
    paths = f"{stage / 'addons'},{live_options()['addons_path']}"
    config(cfg, data, database, port, paths)
    unit = database.lower()
    test_options = ("--test-tags=/step_machinery_category_cost",) if module == "step_machinery_category_cost" else ()
    isolated(COMMUNITY, cfg, unit + "-install", work / "install.log",
             "-d", database, "--no-http", "--stop-after-init", "--without-demo=all",
             "-u" if upgrading else "-i", module, *test_options)
    versions = installed(database)
    assert versions[module] == [candidate, "LGPL-3"]
    same_versions = {name: spec for name, spec in versions.items() if name != module}
    assert same_versions == {name: spec for name, spec in before.items() if name != module}
    if module == "step_machinery_dashboard":
        for table in ("step_hrs_machinery", "step_hrs_machinery_line", "real_cost_machinery", "fleet_vehicle"):
            sql = f"SELECT md5(coalesce(jsonb_agg(to_jsonb(r) ORDER BY id)::text, '[]')) FROM {table} r"
            assert query(database, sql) == query(LIVE, sql), f"The dashboard changed {table}"
    if module == "step_machinery_category_cost":
        assert re.search(r"0 failed, 0 error\(s\) of [1-9][0-9]* tests", (work / "install.log").read_text())
        verify_category_data(database)
    seed = HERE / (scenario + "_seed.py")
    if seed.is_file():
        isolated(COMMUNITY, cfg, unit+"-seed", work/"seed.log", "shell", "-d", database,
                 "--no-http", "--log-level=error", payload=seed.read_text(encoding="utf-8"))
    return files, cfg, versions, paths


def exercise(work, cfg, database, scenario, case, overlay=None, *, live=False):
    log = work / ("live-flow.log" if live else "flow.log")
    source = HERE / (f"verify_{scenario}.py" if case == "T300" else
                     "verify_machinery_dashboard.py" if case == "T296" else scenario + "_flow.py")
    payload = source.read_text(encoding="utf-8")
    if case == "T300":
        payload = f"ROOT={str(overlay)!r}\n" + payload
    isolated(COMMUNITY, cfg, database.lower()+"-flow", log, "shell", "-d", database,
             "--no-http", "--log-level=error", payload=payload)
    assert f"CASE_FLOW_OK {case}" in log.read_text(encoding="utf-8")


def certify(stage, case, commit, module, scenario, port, release):
    stage.mkdir()
    stage.chmod(0o711)
    (stage/"addons").mkdir(mode=0o755)
    (stage/"addons").chmod(0o755)
    addon = stage/"addons"/module
    package = None
    if case in PACKAGE_CASES:
        import manage_management
        manage_management.MODULES = (module,)
        package = hashlib.sha256(release.read_bytes()).hexdigest()
        manifest = manage_management.extract(release, stage / "addons")
        assert manifest["commit"] == commit
    else:
        shutil.copytree(HERE.parents[1]/module, addon, ignore=shutil.ignore_patterns("__pycache__"))
    for path in (addon, *addon.rglob("*")):
        path.chmod(0o755 if path.is_dir() else 0o644)
    config_hash = cfg_digest()
    snapshot = backup(stage)
    database = f"MINERIA_{case}_QA_{commit[:10].upper()}"
    try:
        _, cfg, versions, _ = prepare(stage, stage, module, scenario, database, port, snapshot)
        exercise(stage, cfg, database, scenario, case, stage / "addons")
    finally:
        pg("dropdb", "--if-exists", database)
    proof = dict(commit=commit, sha256=source_hash(addon), versions=versions, source_config=config_hash, package=package)
    (stage/"certificate.json").write_text(json.dumps(proof), encoding="utf-8")
    print("CASE_CERTIFIED", case, stage, json.dumps(proof), flush=True)


def publish(stage, case, commit, module, scenario, port, release):
    proof = json.loads((stage/"certificate.json").read_text(encoding="utf-8"))
    assert proof["commit"] == commit and proof["sha256"] == source_hash(stage/"addons"/module)
    if case in PACKAGE_CASES:
        assert proof["package"] == hashlib.sha256(release.read_bytes()).hexdigest()
    assert cfg_digest() == proof["source_config"], "Mining changed since this case was certified"
    suffix = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    work = stage / ("publish-" + suffix)
    work.mkdir(mode=0o711)
    work.chmod(0o711)
    database = f"MINERIA_{case}_NEXT_{suffix}"
    archive = f"MINERIA_{case}_BEFORE_{suffix}"
    snapshot = backup(work)
    files, cfg, versions, paths = prepare(stage, work, module, scenario, database, port, snapshot)
    exercise(work, cfg, database, scenario, case, stage / "addons")
    assert versions == proof["versions"] and proof["sha256"] == source_hash(stage/"addons"/module)
    after = files.parents[1]/"live.conf"
    config(after, files.parents[1], LIVE, 8108, paths)
    changed_database = changed_files = changed_config = False
    run("systemctl", "stop", SERVICE)
    try:
        assert snapshot == data_digest(LIVE), "Live data changed since the publication backup"
        assert cfg_digest() == proof["source_config"]
        rename_databases(LIVE, archive, database, LIVE)
        changed_database = True
        files.rename(files.with_name(LIVE))
        changed_files = True
        os.replace(after, LIVE_CONFIG)
        changed_config = True
        run("systemctl", "start", SERVICE)
        wait_for_login(8108)
        assert installed(LIVE) == versions
        if case == "T300":
            exercise(work, LIVE_CONFIG, LIVE, scenario, case, stage / "addons", live=True)
    except Exception:
        run("systemctl", "stop", SERVICE)
        if changed_config:
            shutil.copy2(work/"odoo.before.conf", LIVE_CONFIG)
            shutil.chown(LIVE_CONFIG, ODOO_USER, 0)
        if changed_files:
            files.with_name(LIVE).rename(files)
        if changed_database:
            rename_databases(LIVE, database, archive, LIVE)
        run("systemctl", "start", SERVICE)
        raise
    (work/"verified.json").write_text(json.dumps(dict(**proof, archive=archive)), encoding="utf-8")
    print("CASE_PUBLISHED", case, work, flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("certify","publish"))
    parser.add_argument("case", choices=CASES)
    parser.add_argument("commit")
    parser.add_argument("--release", type=Path)
    args = parser.parse_args()
    assert os.geteuid() == 0 and os.uname().nodename == "odoo-new"
    assert re.fullmatch("[0-9a-f]{40}", args.commit)
    assert bool(args.release) == (args.case in PACKAGE_CASES)
    if args.case == "T300":
        qa = Path("/opt/steps-validation") / ("management_development_t300d" + args.commit[:8])
        proof = json.loads((qa / "qa_passed.json").read_text())
        assert proof["commit"] == args.commit and proof["business_preserved"]
        assert proof["release_sha256"] == hashlib.sha256(args.release.read_bytes()).hexdigest()
    assert run("git", "-C", COMMUNITY, "rev-parse", "HEAD",
               capture_output=True, text=True).stdout.strip() == PIN
    assert str(COMMUNITY/"odoo-bin") in run(
        "systemctl", "show", "-p", "ExecStart", SERVICE, capture_output=True, text=True,
    ).stdout
    os.umask(0o077)
    with open(LOCK, "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        stage = ROOT/f"{args.case.lower()}-{args.commit[:12]}"
        operation = certify if args.mode == "certify" else publish
        operation(stage, args.case, args.commit, *CASES[args.case], args.release)


if __name__ == "__main__":
    main()
