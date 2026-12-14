"""Certify and publish the operational panel in Desarrollo."""

import argparse
import fcntl
import json
from pathlib import Path
import os
import re

from release_nursery_navigation import TABLES as NAVIGATION_TABLES
from release_nursery_review import (
    BACKUP_ROOT, DATABASE, HERE, MODULE, ODOO, PORTAL, TARGET,
    assert_idle, assert_versions, check, deploy, file_hash, get_user, modules, odoo,
)


TABLES = NAVIGATION_TABLES + ("quality_check", "step_nursery_quality_measurement")
CHECKS = {"panel_menu", "panel_form", "panel_filters", "panel_refresh", "component_form", "mortality_form"}


def review(config, database, user, stage, company_id, *, live, cost_totals_order_id=None):
    source = f"""
from lxml import etree
from odoo.tools import float_compare

company = env['res.company'].browse({company_id}).exists()
assert company.step_nursery_company
operators = company.user_ids & env.ref('{MODULE}.group_nursery_operator').users
reviewer = (operators & env.ref('account.group_account_manager').users).filtered(
    lambda user: user.active and not user.share
)[:1]
assert reviewer
review = env(user=reviewer.id, su=False, context=dict(env.context, allowed_company_ids=company.ids,
                                                   lang='en_US', tz='America/Santiago'))
menu = review.ref('{MODULE}.menu_nursery_operational_panel')
assert menu.id in review['ir.ui.menu']._visible_menu_ids()
model = review[menu.action.res_model]
form = model.get_view(view_id=menu.action.view_id.id, view_type='form')['arch']
for field in ('period', 'season_id', 'partner_id', 'production_id', 'species_id', 'action_refresh'):
    assert field in form
mo = review['mrp.production'].search([('company_id', '=', company.id), ('state', '!=', 'cancel'),
    '|', ('step_nursery_order', '=', True), ('step_nursery_plan_ids', '!=', False)], limit=1)
assert mo
panel = model.create({{'period': 'week', 'production_id': mo.id}})
assert panel.action_refresh()['res_id'] == panel.id
for title in ('Producción', 'Planificación', 'Costos', 'Calidad', 'Ocupación de invernaderos',
              'Costo por bandeja', 'Pérdidas · Siembra', 'Estándar', 'Producción disponible', 'Rechazo'):
    assert title in panel.panel, title
workorders = review['mrp.workorder']
work_form = etree.fromstring(workorders.get_view(view_id=review.ref(
    'mrp.mrp_production_workorder_form_view_inherit').id, view_type='form')['arch'])
for field in ('date', 'step_nursery_component_standard', 'step_nursery_component_consumed',
              'step_nursery_component_loss'):
    assert work_form.xpath("//page[@name='components']//field[@name=$field]", field=field)
assert work_form.xpath("//field[@name='step_nursery_seeds_used']")
quality_users = company.user_ids & env.ref('quality.group_quality_user').users
quality = quality_users.filtered(lambda user: user.active and not user.share)[:1]
assert quality
quality_form = env(user=quality.id, su=False, context=review.context)['quality.check'].get_view(view_type='form')
quality_arch = etree.fromstring(quality_form['arch'])
assert quality_arch.xpath("//page[@name='nursery_measurements']//field[@name='step_nursery_dead_plants']")
if {cost_totals_order_id!r}:
    manager = (operators & env.ref('mrp.group_mrp_manager').users).filtered(
        lambda user: user.active and not user.share
    )[:1]
    assert manager
    manufacturing = env(user=manager.id, su=False, context=review.context)
    order = manufacturing['mrp.production'].browse({cost_totals_order_id!r}).exists()
    assert order.company_id == company and order.step_is_nursery_manufacturing
    cycle, = order.step_nursery_plan_ids.cycle_id
    for menu_key, model in (('menu_nursery_cycle', cycle._name), ('menu_nursery_manufacturing', order._name)):
        entry = manufacturing.ref('{MODULE}.' + menu_key)
        assert entry.id in manufacturing['ir.ui.menu']._visible_menu_ids() and entry.action.res_model == model
    cycle_view = etree.fromstring(cycle.get_view(view_type='form')['arch'])
    cycle_fields = cycle_view.xpath("//field[@name='operation_ids']/list/field[@name='step_nursery_standard_tray_cost']")
    assert len(cycle_fields) == 1 and cycle_fields[0].get('sum')
    orders = order.workorder_ids
    list_view = manufacturing.ref('mrp.mrp_production_workorder_tree_editable_view_mo_form')
    list_arch = etree.fromstring(orders.get_view(view_id=list_view.id, view_type='list')['arch'])
    for field in ('step_nursery_standard_tray_cost', 'step_nursery_standard_stage_total'):
        columns = list_arch.xpath("//list/field[@name=$field]", field=field)
        assert len(columns) == 1 and columns[0].get('sum')
    rate_total = sum(orders.mapped('step_nursery_standard_tray_cost'))
    operation_total = sum(cycle.operation_ids.mapped('step_nursery_standard_tray_cost'))
    value_total = sum(orders.mapped('step_nursery_standard_stage_total'))
    assert orders and order.step_nursery_standard_trays
    assert company.currency_id.compare_amounts(value_total, rate_total * order.step_nursery_standard_trays) == 0
    if not {live!r}:
        operation = (cycle.operation_ids & orders.operation_id)[:1]
        assert operation
        qty = len(orders.filtered(lambda work: work.operation_id == operation))
        operation.step_nursery_standard_tray_cost += 1
        digits = env['decimal.precision'].precision_get('Product Price')
        assert float_compare(sum(cycle.operation_ids.mapped('step_nursery_standard_tray_cost')),
                             operation_total + 1, precision_digits=digits) == 0
        assert float_compare(sum(orders.mapped('step_nursery_standard_tray_cost')),
                             rate_total + qty, precision_digits=digits) == 0
        assert company.currency_id.compare_amounts(sum(orders.mapped('step_nursery_standard_stage_total')),
                                                   value_total + order.step_nursery_standard_trays * qty) == 0
    print('NURSERY_COST_TOTALS_VERIFIED', order.id, cycle.id, len(orders))
env.cr.rollback()
print('NURSERY_PANEL_REVIEW_VERIFIED', mo.id)
"""
    log = stage / ("operational-panel-live.log" if live else "operational-panel-copy.log")
    output = odoo(config, database, user, ODOO, log, source)
    marker, = (line for line in output.splitlines() if line.startswith("NURSERY_PANEL_REVIEW_VERIFIED "))
    if cost_totals_order_id:
        totals, = (line for line in output.splitlines() if line.startswith("NURSERY_COST_TOTALS_VERIFIED "))
    if live:
        print(marker, flush=True)
        if cost_totals_order_id:
            print(totals, flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("qa", "deploy", "verify"))
    parser.add_argument("commit")
    parser.add_argument("--company-id", type=int, required=True)
    parser.add_argument("--cost-totals-order-id", type=int)
    args = parser.parse_args()
    assert os.geteuid() == 0 and re.fullmatch(r"[a-f0-9]{40}", args.commit)
    assert (TARGET["database"], TARGET["role"], TARGET["url"]) == (DATABASE, "qa", PORTAL)
    assert os.path.ismount("/srv/odoo-data")
    validation = BACKUP_ROOT.with_name("nursery-panel-formulas-validation")
    validation.mkdir(mode=0o711, exist_ok=True)
    run_id = ("nt" if args.cost_totals_order_id else "np") + args.commit[:8]
    release_modules = (MODULE,)
    stage = validation / ("nursery-dev_" + run_id)
    checks = CHECKS | ({"cycle_and_workorder_cost_totals"} if args.cost_totals_order_id else set())
    identity = {"company_id": args.company_id, "tool_sha256": file_hash(Path(__file__)),
                "cost_totals_order_id": args.cost_totals_order_id}
    with open("/run/lock/steps-environments.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        assert_idle()
        if args.action == "qa":
            installed, _ = assert_versions(DATABASE, HERE.parents[1], release_modules)

            def verify(config, db, user, work, _port):
                review(config, db, user, work, args.company_id, live=False, cost_totals_order_id=args.cost_totals_order_id)
                assert modules(DATABASE) == installed
                return {"passed": sorted(checks), "source_modules": installed, **identity}

            check(run_id, commit=args.commit, upgrade_modules=release_modules, review=verify,
                  protected_tables=TABLES, validation_root=validation)
        else:
            proof = json.loads((stage / "result.json").read_text())
            assert proof["commit"] == args.commit
            assert all(proof["browser"][key] == value for key, value in identity.items())
            if args.action == "deploy":
                BACKUP_ROOT.mkdir(mode=0o700, exist_ok=True)
                deploy(stage, args.commit, release_modules, TABLES, review_checks=checks, backup_root=BACKUP_ROOT)
            receipt = json.loads((stage / "deployed.json").read_text())
            assert receipt["commit"] == args.commit and modules(DATABASE)[MODULE] == receipt["versions"][MODULE]
            review(Path(TARGET["config"]), DATABASE, get_user(TARGET["service"]), stage, args.company_id, live=True,
                   cost_totals_order_id=args.cost_totals_order_id)


if __name__ == "__main__":
    main()
