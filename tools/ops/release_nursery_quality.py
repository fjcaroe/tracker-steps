"""Certify nursery measurements on native Quality checks and release it only to Desarrollo."""

import argparse
import fcntl
import json
import os
from pathlib import Path
import re

from release_nursery_review import (
    DATABASE, HERE, ODOO, PORTAL, PROTECTED_TABLES, TARGET, assert_idle,
    assert_versions, check, deploy, file_hash, get_user, modules, odoo,
)


MODULE = "step_nursery_operations"
TABLES = PROTECTED_TABLES + ("quality_check", "quality_point")
CHECKS = {"quality_menu", "quality_form", "quality_measurements", "quality_units"}
VARIABLE_CHECKS = {"quality_variable_catalog", "quality_point_variables", "quality_variable_configuration"}
BACKUPS = Path("/srv/odoo-data/managed-ticket-artifacts/nursery-quality")


def verify(conf, database, user, stage, company_id, ticket_check_id, *, live):
    source = f"""
from lxml import etree

company = env['res.company'].browse({company_id}).exists()
assert company and company.step_nursery_company
scope = env(context=dict(env.context, allowed_company_ids=company.ids))
native = scope['quality.check'].browse({ticket_check_id}).exists()
assert native.company_id == company and native.production_id
group = env.ref('quality.group_quality_user')
reviewers = (company.user_ids & group.users).filtered(lambda u: u.active and not u.share)
assert reviewers, 'The company has no internal reviewer with the native Quality role'
review = scope(user=reviewers[0].id, su=False)
menu = review.ref('quality_control.menu_quality_checks')
assert menu.id in review['ir.ui.menu']._visible_menu_ids() and menu.action.res_model == 'quality.check'
target = native.with_env(review)
target.check_access('read')
assert target.step_nursery_quality
form = etree.fromstring(review['quality.check'].get_view(view_type='form')['arch'])
page, = form.xpath("//page[@name='nursery_measurements']")
assert page.get('invisible') == 'not step_nursery_quality'
for name in ('product_id', 'total_trays', 'total_plants', 'labor_id', 'sample_trays', 'sample_plants',
             'measurement_uom_id', 'failure_qty', 'failure_rate'):
    assert page.xpath(".//field[@name=$name]", name=name)
units = review['uom.uom'].search([('step_quality_basis', '!=', False)])
assert set(units.mapped('step_quality_basis')) == {{'tray', 'plant', 'weight', 'unit'}}
if not {live!r}:
    labor = review['product.template'].search([('is_labor', '=', True), '|',
        ('company_id', '=', False), ('company_id', '=', company.id)], limit=1)
    if not labor:
        labor = scope['product.template'].create({{'name': 'Inspección QA', 'is_labor': True,
            'company_id': company.id}}).with_env(review)
    plant = units.filtered(lambda u: u.step_quality_basis == 'plant')[:1]
    states = target.quality_state
    target.write({{'step_nursery_measurement_ids': [(0, 0, {{
        'labor_id': labor.id, 'sample_plants': 4, 'measurement_uom_id': plant.id, 'failure_qty': 1,
    }})]}})
    line = target.step_nursery_measurement_ids[-1]
    assert line.total_plants >= 4 and line.has_failure_rate
    assert abs(line.failure_rate - 1.0 / line.sample_plants) < 1e-8
    assert target.quality_state == states
env.cr.rollback()
print('NURSERY_QUALITY_VERIFIED')
"""
    log = stage / ("quality-live.log" if live else "quality-copy.log")
    assert "NURSERY_QUALITY_VERIFIED" in odoo(conf, database, user, ODOO, log, source)


def verify_variables(conf, database, user, stage, company_id, *, live):
    source = f"""
from lxml import etree

company = env['res.company'].browse({company_id}).exists()
assert company.step_nursery_company
group = env.ref('quality.group_quality_manager')
reviewer = (company.user_ids & group.users).filtered(lambda item: item.id > 1 and item.active and not item.share)[:1]
assert reviewer
review = env(user=reviewer.id, su=False, context=dict(env.context, allowed_company_ids=company.ids))
menu = review.ref('step_nursery_operations.menu_nursery_quality_variables')
menus = review['ir.ui.menu']
visible = menus._visible_menu_ids()
assert menu.id in visible and menu.action.res_model == 'step.nursery.quality.variable'
point_menus = menus.search([('id', 'in', list(visible)), ('action', '!=', False)])
assert point_menus.filtered(lambda item: item.action._name == 'ir.actions.act_window'
                           and item.action.res_model == 'quality.point')
assert review['ir.module.module'].sudo().search([('name', '=', 'step_nursery_operations')]).latest_version == '18.0.1.21.0'
catalog = review[menu.action.res_model]
form = etree.fromstring(catalog.get_view(view_type='form')['arch'])
assert form.xpath("//field[@name='control_stage']")
expected = {{
    'receipt': {{'Germinación', 'Pureza varietal'}},
    'production': {{'Emergencia', 'Uniformidad', 'Vigor'}},
    'dispatch': {{'Altura', 'Sanidad', 'Plantas viables'}},
}}
for control, variables in expected.items():
    found = catalog.search([('company_id', '=', company.id), ('control_stage', '=', control)])
    assert variables <= set(found.mapped('name'))
points = review['quality.point']
view = etree.fromstring(points.get_view(view_type='form')['arch'])
page, = view.xpath("//page[@name='nursery_quality_variables']")
for field in ('variable_id', 'acceptance_rate', 'lot_sample_rate', 'measurement_uom_id'):
    assert page.xpath(".//field[@name=$name]", name=field)
for name, control in (('QCP00002', 'receipt'), ('QCP00003', 'production'), ('QCP00012', 'dispatch')):
    point = points.search([('name', '=', name), ('company_id', '=', company.id)])
    point.ensure_one()
    assert expected[control] <= set(point.step_nursery_variable_ids.variable_id.mapped('name'))
if not {live!r}:
    production = points.search([('name', '=', 'QCP00003'), ('company_id', '=', company.id)])
    line = production.step_nursery_variable_ids.filtered(lambda item: item.variable_id.name == 'Emergencia')
    line.ensure_one()
    unit = review['uom.uom'].search([('step_quality_basis', '=', 'plant')], limit=1)
    assert unit
    line.write({{'acceptance_rate': 0.95, 'lot_sample_rate': 0.08, 'measurement_uom_id': unit.id}})
    line.invalidate_recordset()
    assert (line.acceptance_rate, line.lot_sample_rate, line.measurement_uom_id) == (0.95, 0.08, unit)
env.cr.rollback()
print('NURSERY_QUALITY_VARIABLES_OK')
"""
    log = stage / ("variables-live.log" if live else "variables-copy.log")
    assert "NURSERY_QUALITY_VARIABLES_OK" in odoo(conf, database, user, ODOO, log, source)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("qa", "deploy", "verify"))
    parser.add_argument("commit")
    parser.add_argument("--company-id", type=int, required=True)
    parser.add_argument("--quality-check-id", type=int)
    parser.add_argument("--variables", action="store_true")
    args = parser.parse_args()
    if args.variables == bool(args.quality_check_id):
        parser.error("Select either --variables or --quality-check-id")
    assert os.geteuid() == 0 and re.fullmatch(r"[a-f0-9]{40}", args.commit)
    assert (TARGET["database"], TARGET["role"], TARGET["url"]) == (DATABASE, "qa", PORTAL)
    assert os.path.ismount("/srv/odoo-data")
    BACKUPS.mkdir(mode=0o700, exist_ok=True)
    run_id = ("qv" if args.variables else "nq") + args.commit[:8]
    validation = BACKUPS.with_name("nursery-quality-validation")
    validation.mkdir(mode=0o711, exist_ok=True)
    stage = validation / ("nursery-dev_" + run_id)
    release_modules = (MODULE,)
    identity = {"company_id": args.company_id, "quality_check_id": args.quality_check_id,
                "tool_sha256": file_hash(Path(__file__))}
    checks = VARIABLE_CHECKS if args.variables else CHECKS

    def verify_case(conf, db, user, work, *, live):
        if args.variables:
            verify_variables(conf, db, user, work, args.company_id, live=live)
        else:
            verify(conf, db, user, work, args.company_id, args.quality_check_id, live=live)

    with open("/run/lock/steps-environments.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        assert_idle()
        if args.action == "qa":
            installed, _ = assert_versions(DATABASE, HERE.parents[1], release_modules)

            def review(conf, db, user, work, port):
                verify_case(conf, db, user, work, live=False)
                assert modules(DATABASE) == installed
                return {"passed": sorted(checks), "source_modules": installed, **identity}

            check(run_id, commit=args.commit, upgrade_modules=release_modules, review=review,
                  protected_tables=TABLES, validation_root=validation)
        else:
            proof = json.loads((stage / "result.json").read_text())
            assert proof["commit"] == args.commit
            assert all(proof["browser"][key] == value for key, value in identity.items())
            if args.action == "deploy":
                deploy(stage, args.commit, release_modules, TABLES,
                       review_checks=checks, backup_root=BACKUPS)
            receipt = json.loads((stage / "deployed.json").read_text())
            assert receipt["commit"] == args.commit and modules(DATABASE)[MODULE] == receipt["versions"][MODULE]
            verify_case(Path(TARGET["config"]), DATABASE, get_user(TARGET["service"]), stage, live=True)
            print("NURSERY_QUALITY_VERIFIED", receipt["versions"], flush=True)


if __name__ == "__main__":
    main()
