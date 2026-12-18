"""Certify and publish Forecast budget and material reports in Desarrollo."""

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

ROOT = BACKUP_ROOT.with_name("nursery-budget")
TABLES = PROTECTED_TABLES + ("step_nursery_forecast", "step_nursery_forecast_result", "step_nursery_forecast_material",
                             "step_nursery_plan_stage", "stock_move", "stock_valuation_layer")
CHECKS = {"budget_menu", "budget_pivot", "budget_totals", "budget_planned_dates", "materials_pivot",
          "materials_quantities_values", "materials_dates"}


def verify(config, database, user, stage, company_id, forecast_id, *, live):
    source = f"""
from lxml import etree
from odoo import fields
from odoo.tools import float_compare

company = env['res.company'].browse({company_id}).exists()
reviewers = company.user_ids & env.ref('{MODULE}.group_nursery_operator').users
reviewers &= env.ref('account.group_account_user').users & env.ref('mrp.group_mrp_user').users
reviewer = reviewers.filtered(lambda user: user.active and not user.share)[:1]
assert company.step_nursery_company and reviewer
review = env(user=reviewer.id, su=False, context=dict(env.context, allowed_company_ids=company.ids, tz='America/Santiago'))
menus = review['ir.ui.menu'].load_menus(False)
parent = review.ref('{MODULE}.menu_nursery_budget_reports')
assert parent.id in menus[review.ref('{MODULE}.menu_nursery_planning').id]['children']
forecast = review['step.nursery.forecast'].browse({forecast_id}).exists()
assert forecast and forecast.state == 'valued' and forecast.company_id == company
currency = company.currency_id
lines = review['step.nursery.budget.line']
results = {{}}
for kind in ('budget', 'materials'):
    menu = review.ref('{MODULE}.menu_nursery_' + kind + '_report')
    assert menu.id in menus[parent.id]['children']
    assert menu.action.res_model == 'step.nursery.budget.report'
    form = etree.fromstring(review[menu.action.res_model].get_view(view_id=menu.action.view_id.id, view_type='form')['arch'])
    assert form.xpath('//button[@name="action_open"]')
    wizard = review[menu.action.res_model].create({{'kind': kind}})
    action = wizard.action_open()
    assert [mode for _, mode in action['views']] == ['pivot', 'list']
    pivot = etree.fromstring(lines.get_view(view_id=action['views'][0][0], view_type='pivot')['arch'])
    search = etree.fromstring(lines.get_view(view_id=action['search_view_id'], view_type='search')['arch'])
    assert pivot.xpath('//field[@name="amount"]')
    for dimension in ('by_species', 'by_season', 'by_year', 'by_quarter', 'by_month', 'by_week', 'by_product', 'by_customer'):
        assert search.xpath('//filter[@name=$name]', name=dimension), dimension
    domain = action['domain'] + [('forecast_id', '=', forecast.id)]
    rows = lines.search(domain)
    assert rows and rows.production_id == forecast.production_ids
    dimensions = ['planned_date:month', 'season_id', 'species_id', 'product_id', 'partner_id']
    measures = ['amount:sum'] if kind == 'budget' else ['amount:sum', 'quantity:sum']
    groups = lines.read_group(domain, measures, dimensions, lazy=False)
    total = sum(row.amount for row in rows)
    assert currency.compare_amounts(sum(row['amount'] for row in groups), total) == 0
    assert rows.filtered('season_id') and rows.filtered('species_id')
    assert rows.filtered('product_id') and rows.filtered('partner_id')
    for row in rows:
        plan = row.production_id.step_nursery_plan_ids.filtered(lambda item: item.order_id == forecast.sale_id)
        if row.operation_id:
            stages = plan.stage_ids.filtered(lambda stage: stage.operation_id == row.operation_id)
            assert len(set(stages.mapped('start_date'))) == 1 and row.planned_date == stages[:1].start_date
        elif kind == 'materials' or row.concept == 'Materiales':
            assert row.planned_date == fields.Date.context_today(wizard, row.production_id.date_start)
    if kind == 'budget':
        total_cost = forecast.result_ids.filtered(lambda result: result.sequence == 40).standard_amount
        expected = forecast.currency_id._convert(total_cost, currency, company, fields.Date.to_date(forecast.order_date), round=False)
        assert currency.compare_amounts(total, expected) == 0, (total, expected)
        assert rows.filtered('operation_id')
    else:
        assert pivot.xpath('//field[@name="quantity"]') and rows.filtered('material_id')
        for material in forecast.material_ids.grouped('product_id').values():
            matching = rows.filtered(lambda row: row.material_id == material.product_id)
            expected_qty = sum(material.mapped('standard_qty'))
            assert float_compare(sum(matching.mapped('quantity')), expected_qty, precision_rounding=material.uom_id.rounding) == 0
            assert matching.uom_id == material.uom_id
            expected = forecast.currency_id._convert(sum(material.mapped('consumption_amount')), currency,
                                                     company, fields.Date.to_date(forecast.order_date), round=False)
            assert currency.compare_amounts(sum(matching.mapped('amount')), expected) == 0
    results[kind] = total
print('NURSERY_BUDGET_REPORTS_OK', results)
env.cr.rollback()
"""
    log = stage / ("budget-live.log" if live else "budget-copy.log")
    output = odoo(config, database, user, ODOO, log, source)
    marker, = (line for line in output.splitlines() if line.startswith("NURSERY_BUDGET_REPORTS_OK "))
    print(marker, flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("qa", "deploy", "verify"))
    parser.add_argument("commit")
    parser.add_argument("--company-id", type=int, required=True)
    parser.add_argument("--forecast-id", type=int, required=True)
    args = parser.parse_args()
    assert os.geteuid() == 0 and re.fullmatch("[a-f0-9]{40}", args.commit)
    assert (TARGET["database"], TARGET["role"], TARGET["url"]) == (DATABASE, "qa", PORTAL)
    ROOT.mkdir(mode=0o711, exist_ok=True)
    run_id = "bu" + args.commit[:8]
    stage = ROOT / ("nursery-dev_" + run_id)
    identity = {"company_id": args.company_id, "forecast_id": args.forecast_id, "release_tool": file_hash(Path(__file__))}
    with open("/run/lock/steps-environments.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        assert_idle()
        if args.action == "qa":
            installed, _ = assert_versions(DATABASE, HERE.parents[1], (MODULE,))

            def review(config, db, user, folder, _port):
                verify(config, db, user, folder, args.company_id, args.forecast_id, live=False)
                assert modules(DATABASE) == installed
                return {"passed": sorted(CHECKS), "source_modules": installed, **identity}

            check(run_id, commit=args.commit, upgrade_modules=(MODULE,), review=review,
                  protected_tables=TABLES, validation_root=ROOT)
            return
        proof = json.loads((stage / "result.json").read_text())
        assert proof["commit"] == args.commit and all(proof["browser"][key] == value for key, value in identity.items())
        if args.action == "deploy":
            deploy(stage, args.commit, (MODULE,), TABLES, review_checks=CHECKS, backup_root=ROOT)
        receipt = json.loads((stage / "deployed.json").read_text())
        assert receipt["commit"] == args.commit and modules(DATABASE)[MODULE] == receipt["versions"][MODULE]
        verify(Path(TARGET["config"]), DATABASE, get_user(TARGET["service"]), stage,
               args.company_id, args.forecast_id, live=True)
        print("NURSERY_BUDGET_RELEASE_VERIFIED", receipt["versions"], flush=True)


if __name__ == "__main__":
    main()
