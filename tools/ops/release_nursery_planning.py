"""Certify the planning navigation and sowing order report in Desarrollo."""

import argparse
import fcntl
import json
import os
from pathlib import Path
import re

from release_nursery_review import (
    BACKUP_ROOT, DATABASE, HERE, MODULE, ODOO, PORTAL, PROTECTED_TABLES, TARGET,
    assert_idle, assert_versions, check, deploy, file_hash, get_user, modules, odoo,
)


TABLES = PROTECTED_TABLES + ("step_nursery_plan_stage",)
CHECKS = {"planning_menu", "existing_plan_form", "order_report_pivot", "stage_report_pivot", "report_totals"}


def verify(config, database, user, stage, company_id, *, live):
    source = f"""
from lxml import etree

company = env["res.company"].browse({company_id}).exists()
assert company and company.step_nursery_company
operators = company.user_ids & env.ref("{MODULE}.group_nursery_operator").users
reviewer = operators.filtered(lambda user: user.active and not user.share)[:1]
assert reviewer, "No nursery operator in the company"
review = env(user=reviewer.id, su=False, context=dict(env.context, allowed_company_ids=company.ids))
menus = review["ir.ui.menu"].load_menus(False)

planning = review.ref("{MODULE}.menu_nursery_planning")
plans_menu = review.ref("{MODULE}.menu_nursery_plan")
reports = review.ref("{MODULE}.menu_nursery_planning_reports")
report = review.ref("{MODULE}.menu_nursery_plan_report")
stage_report = review.ref("{MODULE}.menu_nursery_plan_stage_report")
assert plans_menu.id in menus[planning.id]["children"]
assert reports.id in menus[planning.id]["children"]
assert report.id in menus[reports.id]["children"]
assert stage_report.id in menus[reports.id]["children"]

plans = review["step.nursery.plan"]
form = etree.fromstring(plans.get_view(view_type="form")["arch"])
assert form.xpath("//field[@name='stage_ids']")
assert plans_menu.action == review.ref("{MODULE}.action_nursery_plan")
action = report.action
orders_report = review["step.nursery.plan.report"]
assert action.res_model == orders_report._name
assert action.search_view_id == review.ref("{MODULE}.view_nursery_plan_report_search")
views = orders_report.get_views(action.views, options={{"action_id": action.id}})["views"]
assert all(kind in views for kind in ("pivot", "list"))
pivot = etree.fromstring(views["pivot"]["arch"])
for name in ("species_id", "promised_at", "tray_count", "promised_units"):
    assert pivot.xpath("//field[@name=$name]", name=name), name

domain = [("sale_line_id.order_id.state", "!=", "cancel")]
orders = plans.search(domain)
order_rows = orders_report.search([])
assert orders and orders.mapped("stage_ids") and orders.mapped("partner_id") and order_rows.mapped("species_id")
assert set(order_rows.mapped("plan_id").ids) == set(orders.ids)
assert order_rows[0].action_open_plan()["res_id"] == order_rows[0].plan_id.id
assert not orders_report.has_access("write")
aggregates = ["tray_count:sum", "promised_units:sum"]
assert orders_report._read_group([], aggregates=aggregates) == [
    (sum(orders.mapped("tray_count")), sum(orders.mapped("promised_units")))
]
for groupby in ("species_id", "partner_id", "promised_at:week", "sowing_at:week"):
    groups = orders_report._read_group([], groupby=[groupby], aggregates=["__count", *aggregates])
    assert sum(row[1] for row in groups) == len(orders), groupby
    assert sum(row[2] for row in groups) == sum(orders.mapped("tray_count")), groupby
    assert sum(row[3] for row in groups) == sum(orders.mapped("promised_units")), groupby
phases = review["step.nursery.plan.stage.report"]
phase_action = stage_report.action
phase_views = phases.get_views(phase_action.views, options={{"action_id": phase_action.id}})["views"]
phase_pivot = etree.fromstring(phase_views["pivot"]["arch"])
assert "list" in phase_views and phase_pivot.xpath("//field[@name='start_date']")
phase_rows = phases.search([])
assert not phases.has_access("write")
assert set(phase_rows.ids) == set(orders.mapped("stage_ids").ids)
phase_expected = {{}}
for phase in phase_rows:
    trays, plants = phase_expected.get(phase.operation_id.id, (0, 0))
    phase_expected[phase.operation_id.id] = (trays + phase.plan_id.tray_count, plants + phase.plan_id.promised_units)
phase_totals = {{
    operation.id: (trays, plants)
    for operation, trays, plants in phases._read_group([], ["operation_id"], aggregates)
}}
assert phase_totals == phase_expected
for groupby in ("start_date:week", "promised_at:week", "species_id", "partner_id"):
    groups = phases._read_group([], groupby=[groupby], aggregates=["__count", *aggregates])
    assert sum(row[1] for row in groups) == len(phase_rows), groupby
    assert sum(row[2] for row in groups) == sum(totals[0] for totals in phase_expected.values()), groupby
    assert sum(row[3] for row in groups) == sum(totals[1] for totals in phase_expected.values()), groupby
print("NURSERY_PLANNING_VERIFIED", len(orders), sum(orders.mapped("tray_count")), sum(orders.mapped("promised_units")), len(phase_rows))
env.cr.rollback()
"""
    log = stage / ("planning-live.log" if live else "planning-copy.log")
    output = odoo(config, database, user, ODOO, log, source)
    line, = (line for line in output.splitlines() if line.startswith("NURSERY_PLANNING_VERIFIED "))
    print(line, flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("qa", "deploy", "verify"))
    parser.add_argument("commit")
    parser.add_argument("--company-id", type=int, required=True)
    args = parser.parse_args()
    assert os.geteuid() == 0 and re.fullmatch(r"[a-f0-9]{40}", args.commit)
    assert (TARGET["database"], TARGET["role"], TARGET["url"]) == (DATABASE, "qa", PORTAL)
    assert os.path.ismount("/srv/odoo-data")
    validation = BACKUP_ROOT.with_name("nursery-planning-validation")
    validation.mkdir(mode=0o711, exist_ok=True)
    run_id = "np" + args.commit[:8]
    stage = validation / ("nursery-dev_" + run_id)
    release_modules = (MODULE,)
    identity = {"company_id": args.company_id, "tool_sha256": file_hash(Path(__file__))}

    with open("/run/lock/steps-environments.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        assert_idle()
        if args.action == "qa":
            installed, _ = assert_versions(DATABASE, HERE.parents[1], release_modules)

            def review(config, database, user, work, _port):
                verify(config, database, user, work, args.company_id, live=False)
                assert modules(DATABASE) == installed
                return {"passed": sorted(CHECKS), "source_modules": installed, **identity}

            check(run_id, commit=args.commit, upgrade_modules=release_modules, review=review,
                  protected_tables=TABLES, validation_root=validation)
            return

        proof = json.loads((stage / "result.json").read_text())
        assert proof["commit"] == args.commit
        assert all(proof["browser"][key] == value for key, value in identity.items())
        if args.action == "deploy":
            BACKUP_ROOT.mkdir(mode=0o700, exist_ok=True)
            deploy(stage, args.commit, release_modules, TABLES, review_checks=CHECKS, backup_root=BACKUP_ROOT)
        receipt = json.loads((stage / "deployed.json").read_text())
        assert receipt["commit"] == args.commit and modules(DATABASE)[MODULE] == receipt["versions"][MODULE]
        verify(Path(TARGET["config"]), DATABASE, get_user(TARGET["service"]), stage, args.company_id, live=True)


if __name__ == "__main__":
    main()
