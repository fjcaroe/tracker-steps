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
    "T301": ("step_hr_job_company_cost", "job_company_cost", 8141),
    "T302": ("step_mining_project_budget", "mining_project_budget", 8142),
    "T310": ("step_mining_machinery", "mining_machinery", 8148),
    "T309": ("step_mining_personnel", "mining_personnel", 8147),
    "T306": ("step_mining_ppe_catalog", "mining_ppe_catalog", 8146),
    "T304": ("step_mining_project_budget", "mining_project_budget", 8144),
    "T303": ("step_stock_count_policy", "stock_count_policy", 8143),
    "T338": ("step_maintenance_costs", "maintenance_costs", 8154),
    "T340": ("step_maintenance_report", "maintenance_report", 8155),
    "T342": ("step_partner_sales_profile", "partner_sales_profile", 8157),
}

PACKAGE_CASES = {"T296", "T300", "T301", "T302", "T303", "T304", "T306", "T309", "T310"}
TESTED_CASES = {"T300", "T301", "T302", "T303", "T304", "T306", "T309", "T310"}
TESTED_MODULES = {CASES[case][0] for case in TESTED_CASES}
COUNT_CATEGORY = "step_stock_count_category"
JOB_COMPANION = "step_previred_indicators_community"
RATE_PROVIDER = "step_management_costs"


def provider_module(case):
    return RATE_PROVIDER if case == "T302" else JOB_COMPANION


def verify_native_data(database, tables):
    for table in tables:
        columns = query(LIVE, "SELECT string_agg(quote_ident(column_name), ',' ORDER BY ordinal_position) "
                              "FROM information_schema.columns WHERE table_schema='public' "
                              f"AND table_name='{table}'")
        assert columns
        sql = ("SELECT md5(coalesce(jsonb_agg(to_jsonb(r) ORDER BY id)::text, '[]')) "
               f"FROM (SELECT {columns} FROM {table}) r")
        assert query(database, sql) == query(LIVE, sql), f"Mining installation changed {table}"


def verify_category_data(database):
    tables = ("fleet_vehicle_model_category", "fleet_vehicle", "type_service_machinery",
              "monthly_consumption_line", "monthly_radio_line", "step_hrs_machinery", "step_hrs_machinery_line")
    for table in tables:
        row = "to_jsonb(r)"
        if table == "fleet_vehicle_model_category":
            row += ("-ARRAY['step_fuel_product_id','step_fuel_liters_per_hour','step_fuel_unit_cost',"
                    "'step_standard_monthly_hours','step_fuel_kilometers_per_liter','step_standard_monthly_kilometers']")
        sql = f"SELECT md5(coalesce(jsonb_agg({row} ORDER BY id)::text, '[]')) FROM {table} r"
        assert query(database, sql) == query(LIVE, sql), f"The category cost installation changed {table}"



def configure_job_cost_company(work, cfg, database, unit, company):
    script = f"""
assert env.cr.dbname == {database!r} and env.cr.dbname.startswith(('MINERIA_T301_QA_', 'MINERIA_T301_NEXT_'))
company = env.ref('base.main_company')
assert company.id == {company['company_id']!r} and company.currency_id.name == {company['currency']!r}
company.write({{'rate_base': {company['rate_base']!r}, 'rate_additional': {company['rate_additional']!r}}})
env.cr.commit()
"""
    isolated(COMMUNITY, cfg, unit + "-rates", work / "company-rates.log", "shell", "-d", database,
             "--no-http", "--log-level=error", payload=script)


def verify_job_cost_data(database, company):
    for table in ("hr_job", "hr_employee", "hr_contract", "resource_calendar", "resource_calendar_attendance", "res_company"):
        row = "to_jsonb(r)"
        if table == "hr_job":
            row += ("-ARRAY['step_cost_period','step_cost_calendar_id','step_cost_scheme','step_cost_wage',"
                    "'step_cost_gratuity','step_cost_other_taxable','step_cost_other_nontaxable',"
                    "'step_cost_overtime_rate','step_cost_overtime_limit']")
        if table == "res_company":
            row += "-ARRAY['rate_base','rate_additional','write_date','write_uid']"
        sql = f"SELECT md5(coalesce(jsonb_agg({row} ORDER BY id)::text, '[]')) FROM {table} r"
        assert query(database, sql) == query(LIVE, sql), f"Job costing changed {table}"
    company_id = company['company_id']
    rates = query(database, "SELECT rate_base || '|' || rate_additional FROM res_company "
                            f"WHERE id={company_id}")
    assert tuple(map(float, rates.split("|"))) == (company['rate_base'], company['rate_additional'])
    assert query(database, f"SELECT count(*) FROM res_company WHERE id<>{company_id} "
                           "AND (coalesce(rate_base,0) <> 0 OR coalesce(rate_additional,0) <> 0)") == "0"


def prepare(stage, work, module, scenario, database, port, snapshot, company=None):
    before = installed(LIVE)
    candidate = ast.literal_eval((stage / "addons" / module / "__manifest__.py").read_text(encoding="utf-8"))["version"]
    upgrading = module in before
    if module == "step_machinery_category_cost":
        assert "step_machinery" in before
    if company:
        assert "step_hr" in before and JOB_COMPANION not in before and not upgrading
        assert query(LIVE, "SELECT to_regclass('public.previred_indicator') IS NULL") == "t"
    provider_root = stage / "provider"
    if module == CASES["T302"][0]:
        assert (RATE_PROVIDER in before) == upgrading, "Preserve the existing rate provider"
        assert {"project", "sale_project", "fleet", "hr", "purchase", "account"} <= before.keys()
    if module == CASES["T303"][0]:
        assert {"stock", "calendar"} <= before.keys()
    if module in TESTED_MODULES:
        pending = query(LIVE, "SELECT name || '|' || license || '|' || state FROM ir_module_module "
                             "WHERE state IN ('to upgrade','to install','to remove') ORDER BY name")
        roots = [COMMUNITY / "addons", COMMUNITY / "odoo" / "addons", stage / "addons"]
        if provider_root.is_dir():
            roots.append(provider_root)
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
    overlays = [stage / "addons"]
    targets = {module: [candidate, "LGPL-3"]}
    if module == CASES["T340"][0]:
        assert COUNT_CATEGORY not in before and "step_stock_count_policy" in before
        companion = ast.literal_eval((stage / "addons" / COUNT_CATEGORY / "__manifest__.py").read_text(encoding="utf8"))
        targets[COUNT_CATEGORY] = [companion["version"], "LGPL-3"]
    if provider_root.is_dir():
        overlays.append(provider_root)
        name = JOB_COMPANION if company else RATE_PROVIDER
        provider = ast.literal_eval((provider_root / name / "__manifest__.py").read_text(encoding="utf-8"))
        targets[name] = [provider["version"], "LGPL-3"]
    paths = ",".join([*(str(path) for path in overlays), live_options()["addons_path"]])
    config(cfg, data, database, port, paths)
    unit = database.lower()
    test_options = (f"--test-tags=/{module}",) if module in TESTED_MODULES else ()
    isolated(COMMUNITY, cfg, unit + "-install", work / "install.log",
             "-d", database, "--no-http", "--stop-after-init", "--without-demo=all",
             "-u" if upgrading else "-i", ",".join(targets), *test_options)
    versions = installed(database)
    assert versions == {**before, **targets}, "Unexpected change in installed modules"
    if module == "step_machinery_dashboard":
        for table in ("step_hrs_machinery", "step_hrs_machinery_line", "real_cost_machinery", "fleet_vehicle"):
            sql = f"SELECT md5(coalesce(jsonb_agg(to_jsonb(r) ORDER BY id)::text, '[]')) FROM {table} r"
            assert query(database, sql) == query(LIVE, sql), f"The dashboard changed {table}"
    if module == "step_machinery_category_cost":
        assert re.search(r"0 failed, 0 error\(s\) of [1-9][0-9]* tests", (work / "install.log").read_text())
        verify_category_data(database)
    if module == CASES["T302"][0]:
        assert re.search(r"0 failed, 0 error\(s\) of [1-9][0-9]* tests", (work / "install.log").read_text())
        verify_native_data(database, ("project_project", "project_task", "sale_order", "sale_order_line",
                                      "product_product", "product_template", "res_currency_rate"))
        if upgrading:
            verify_native_data(database, ("step_mining_project_budget_line", "step_management_exchange_rate"))
    if module == CASES["T303"][0]:
        assert re.search(r"0 failed, 0 error\(s\) of [1-9][0-9]* tests", (work / "install.log").read_text())
        verify_native_data(database, ("product_category", "product_template", "product_product", "stock_quant",
                                      "stock_move", "stock_move_line", "stock_location", "calendar_event", "mail_activity"))
    if module == CASES["T306"][0]:
        assert re.search(r"0 failed, 0 error\(s\) of [1-9][0-9]* tests", (work / "install.log").read_text())
        verify_native_data(database, ("hr_job", "hr_employee", "product_template", "product_product",
                                      "product_category", "stock_move", "stock_quant"))
    if module == CASES["T309"][0]:
        assert re.search(r"0 failed, 0 error\(s\) of [1-9][0-9]* tests", (work / "install.log").read_text())
        verify_native_data(database, ("res_company", "hr_employee"))
        payload = '''
companies = env["res.company"].search([])
assert len(companies) == 1 and companies.name == "RentaMaq Teck"
companies.step_mining_company = True
env.cr.commit()
'''
        isolated(COMMUNITY, cfg, unit + "-company", work / "company.log", "shell", "-d", database,
                 "--no-http", "--log-level=error", payload=payload)
    if module == CASES["T310"][0]:
        assert re.search(r"0 failed, 0 error\(s\) of [1-9][0-9]* tests", (work / "install.log").read_text())
        verify_native_data(database, ("fleet_vehicle", "fleet_vehicle_model_category", "fleet_vehicle_odometer",
                                      "step_hrs_machinery", "step_hrs_machinery_line", "project_project",
                                      "account_move", "account_move_line"))
    if module == CASES["T340"][0]:
        verify_native_data(database, ("maintenance_request", "maintenance_equipment", "hr_contract", "hr_employee",
                                      "stock_picking", "stock_move", "stock_move_line", "stock_quant",
                                      "step_maintenance_labor", "step_maintenance_expense",
                                      "step_stock_count_plan", "step_stock_count_assignment", "calendar_event"))
    if module == CASES["T338"][0]:
        verify_native_data(database, ("maintenance_request", "maintenance_equipment", "hr_contract",
                                      "hr_employee", "account_move", "account_move_line", "stock_picking"))
    if module == CASES["T342"][0]:
        verify_native_data(database, ("res_partner", "sale_order", "sale_order_line",
                                      "purchase_order", "purchase_order_line"))
    if company:
        assert re.search(r"0 failed, 0 error\(s\) of 3 tests", (work / "install.log").read_text())
        configure_job_cost_company(work, cfg, database, unit, company)
        verify_job_cost_data(database, company)
    seed = HERE / (scenario + "_seed.py")
    if seed.is_file():
        isolated(COMMUNITY, cfg, unit+"-seed", work/"seed.log", "shell", "-d", database,
                 "--no-http", "--log-level=error", payload=seed.read_text(encoding="utf-8"))
    return files, cfg, versions, paths


def exercise(work, cfg, database, scenario, case, overlay=None, *, live=False):
    log = work / ("live-flow.log" if live else "flow.log")
    source = HERE / (f"verify_{scenario}.py" if case in TESTED_CASES or case in ("T338", "T340", "T342") else
                     "verify_machinery_dashboard.py" if case == "T296" else scenario + "_flow.py")
    payload = source.read_text(encoding="utf-8")
    if case in TESTED_CASES:
        payload = f"ROOT={str(overlay)!r}\n" + payload
    if case in ("T338", "T340", "T342"):
        payload = f"EXERCISE={not live!r}\n" + payload
    if case == "T340":
        payload += "\n" + (HERE / "verify_stock_count_category.py").read_text(encoding="utf8")
    isolated(COMMUNITY, cfg, database.lower()+"-flow", log, "shell", "-d", database,
             "--no-http", "--log-level=error", payload=payload)
    marker = {"T338": "MAINTENANCE_COSTS_VERIFIED", "T342": "PARTNER_SALES_PROFILE_OK"}.get(
        case, f"CASE_FLOW_OK {case}")
    output = log.read_text(encoding="utf-8")
    if case == "T340":
        assert "MAINTENANCE_REPORT_VERIFIED " in output and "STOCK_COUNT_CATEGORY_VERIFIED " in output
    else:
        assert marker in output


def certify(stage, case, commit, module, scenario, port, release, companion=None, company=None):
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
    overlays = [addon]
    if case == "T340":
        count_addon = stage / "addons" / COUNT_CATEGORY
        shutil.copytree(HERE.parents[1] / COUNT_CATEGORY, count_addon, ignore=shutil.ignore_patterns("__pycache__"))
        overlays.append(count_addon)
    if companion:
        provider = stage / "provider"
        provider.mkdir(mode=0o755)
        provider.chmod(0o755)
        name = provider_module(case)
        manage_management.MODULES = (name,)
        manifest = manage_management.extract(companion, provider)
        assert manifest["commit"] == commit
        overlays.append(provider / name)
    for overlay in overlays:
        for path in (overlay, *overlay.rglob("*")):
            path.chmod(0o755 if path.is_dir() else 0o644)
    config_hash = cfg_digest()
    snapshot = backup(stage)
    database = f"MINERIA_{case}_QA_{commit[:10].upper()}"
    try:
        _, cfg, versions, _ = prepare(stage, stage, module, scenario, database, port, snapshot, company)
        exercise(stage, cfg, database, scenario, case, stage / "addons")
    finally:
        pg("dropdb", "--if-exists", database)
    proof = dict(commit=commit, sha256=source_hash(addon), versions=versions, source_config=config_hash, package=package)
    if case == "T340":
        from release_inventory_policy_development import operations_hash
        proof["operations_hash"] = operations_hash(stage / "addons")
    if companion:
        proof.update(companion=hashlib.sha256(companion.read_bytes()).hexdigest(),
                     companion_tree=source_hash(stage / "provider" / provider_module(case)), company=company)
    (stage/"certificate.json").write_text(json.dumps(proof), encoding="utf-8")
    print("CASE_CERTIFIED", case, stage, json.dumps(proof), flush=True)


def publish(stage, case, commit, module, scenario, port, release, companion=None, company=None):
    proof = json.loads((stage/"certificate.json").read_text(encoding="utf-8"))
    assert proof["commit"] == commit and proof["sha256"] == source_hash(stage/"addons"/module)
    if case in PACKAGE_CASES:
        assert proof["package"] == hashlib.sha256(release.read_bytes()).hexdigest()
    if companion:
        assert proof["companion"] == hashlib.sha256(companion.read_bytes()).hexdigest()
        assert proof["companion_tree"] == source_hash(stage / "provider" / provider_module(case))
        assert proof["company"] == company
    if case == "T340":
        from release_inventory_policy_development import operations_hash
        assert proof["operations_hash"] == operations_hash(stage / "addons") == operations_hash(HERE.parents[1])
    assert cfg_digest() == proof["source_config"], "Mining changed since this case was certified"
    suffix = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    work = stage / ("publish-" + suffix)
    work.mkdir(mode=0o711)
    work.chmod(0o711)
    database = f"MINERIA_{case}_NEXT_{suffix}"
    archive = f"MINERIA_{case}_BEFORE_{suffix}"
    snapshot = backup(work)
    files, cfg, versions, paths = prepare(stage, work, module, scenario, database, port, snapshot, company)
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
        if case in TESTED_CASES or case in ("T338", "T340", "T342"):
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
    parser.add_argument("--companion", type=Path)
    parser.add_argument("--company-rates", type=Path)
    parser.add_argument("--wait-for-lease", action="store_true")
    args = parser.parse_args()
    assert os.geteuid() == 0 and os.uname().nodename == "odoo-new"
    assert re.fullmatch("[0-9a-f]{40}", args.commit)
    assert bool(args.release) == (args.case in PACKAGE_CASES)
    assert bool(args.companion) == (args.case in ("T301", "T302"))
    assert bool(args.company_rates) == (args.case == "T301")
    company = None
    if args.company_rates:
        company = json.loads(args.company_rates.read_text(encoding="utf-8"))
        assert set(company) == {"company_id", "currency", "rate_base", "rate_additional", "messages"}
        assert type(company["company_id"]) is int and company["company_id"] > 0
        assert re.fullmatch("[A-Z]{3}", company["currency"])
        assert 0 < company["rate_base"] <= 100 and 0 <= company["rate_additional"] <= 100 - company["rate_base"]
        assert company["messages"] == [11267, 11268]
    if args.case in TESTED_CASES:
        qa = Path("/opt/steps-validation") / (f"management_development_{args.case.lower()}d" + args.commit[:8])
        proof = json.loads((qa / "qa_passed.json").read_text())
        assert proof["commit"] == args.commit and proof["business_preserved"]
        assert proof["release_sha256"] == hashlib.sha256(args.release.read_bytes()).hexdigest()
    if args.case == "T340":
        from release_inventory_policy_development import operations_hash
        stage = Path("/srv/odoo-data/managed-ticket-artifacts/t340-t341-operations") / ("mo" + args.commit[:10])
        proof = json.loads((stage / "qa.json").read_text(encoding="utf8"))
        assert proof["commit"] == args.commit and proof["report"]["exercised"]
        assert proof["package_sha256"] == operations_hash(HERE.parents[1])
        if args.mode == "publish":
            assert (stage / "published.json").is_file()
            assert "STOCK_COUNT_CATEGORY_VERIFIED " in (stage / "live.log").read_text(encoding="utf8")
    if args.case == "T338":
        from move_ecoplantas_to_development import package_hash
        stage = Path("/srv/odoo-data/managed-ticket-artifacts/t338-maintenance") / ("mt" + args.commit[:10])
        proof = json.loads((stage / "qa.json").read_text(encoding="utf8"))
        assert proof["commit"] == args.commit and proof["report"]["exercised"]
        assert proof["package_sha256"] == package_hash(HERE.parents[1] / CASES["T338"][0])
        if args.mode == "publish":
            assert (stage / "published.json").is_file(), "Verify the release in Desarrollo first"
    if args.case == "T342":
        from move_ecoplantas_to_development import package_hash
        stage = Path("/srv/odoo-data/managed-ticket-artifacts/t342-t343-partner-profile") / ("ps" + args.commit[:10])
        proof = json.loads((stage / "qa.json").read_text(encoding="utf8"))
        assert proof["commit"] == args.commit and proof["report"]["exercised"]
        assert proof["package_sha256"] == package_hash(HERE.parents[1] / CASES["T342"][0])
        assert {"sale", "purchase"} <= installed(LIVE).keys()
        if args.mode == "publish":
            assert (stage / "published.json").is_file()
            assert "PARTNER_SALES_PROFILE_OK" in (stage / "live.log").read_text(encoding="utf8")
    assert run("git", "-C", COMMUNITY, "rev-parse", "HEAD",
               capture_output=True, text=True).stdout.strip() == PIN
    assert str(COMMUNITY/"odoo-bin") in run(
        "systemctl", "show", "-p", "ExecStart", SERVICE, capture_output=True, text=True,
    ).stdout
    os.umask(0o077)
    with open(LOCK, "a") as lock:
        flags = fcntl.LOCK_EX if args.wait_for_lease else fcntl.LOCK_EX | fcntl.LOCK_NB
        fcntl.flock(lock, flags)
        stage = ROOT/f"{args.case.lower()}-{args.commit[:12]}"
        operation = certify if args.mode == "certify" else publish
        operation(stage, args.case, args.commit, *CASES[args.case], args.release, args.companion, company)


if __name__ == "__main__":
    main()
