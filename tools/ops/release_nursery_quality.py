"""Certify the greenhouse Quality extension and release it only to Desarrollo."""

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


MODULE = "step_ecoplantas_greenhouse"
TABLES = PROTECTED_TABLES + ("quality_check", "quality_point")
CHECKS = {"quality_menu", "quality_form", "quality_measurements", "quality_units"}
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
    assert abs(line.failure_rate - 1.0 / line.total_plants) < 1e-8
    assert target.quality_state == states
env.cr.rollback()
print('NURSERY_QUALITY_VERIFIED')
"""
    log = stage / ("quality-live.log" if live else "quality-copy.log")
    assert "NURSERY_QUALITY_VERIFIED" in odoo(conf, database, user, ODOO, log, source)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("qa", "deploy", "verify"))
    parser.add_argument("commit")
    parser.add_argument("--company-id", type=int, required=True)
    parser.add_argument("--quality-check-id", type=int, required=True)
    args = parser.parse_args()
    assert os.geteuid() == 0 and re.fullmatch(r"[a-f0-9]{40}", args.commit)
    assert (TARGET["database"], TARGET["role"], TARGET["url"]) == (DATABASE, "qa", PORTAL)
    assert os.path.ismount("/srv/odoo-data")
    BACKUPS.mkdir(mode=0o700, exist_ok=True)
    run_id = "nq" + args.commit[:8]
    validation = BACKUPS.with_name("nursery-quality-validation")
    validation.mkdir(mode=0o711, exist_ok=True)
    stage = validation / ("nursery-dev_" + run_id)
    release_modules = (MODULE,)
    identity = {"company_id": args.company_id, "quality_check_id": args.quality_check_id,
                "tool_sha256": file_hash(Path(__file__))}
    with open("/run/lock/steps-environments.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        assert_idle()
        if args.action == "qa":
            installed, _ = assert_versions(DATABASE, HERE.parents[1], release_modules)

            def review(conf, db, user, work, port):
                verify(conf, db, user, work, args.company_id, args.quality_check_id, live=False)
                assert modules(DATABASE) == installed
                return {"passed": sorted(CHECKS), "source_modules": installed, **identity}

            check(run_id, commit=args.commit, upgrade_modules=release_modules, review=review,
                  protected_tables=TABLES, validation_root=validation, test_module=MODULE)
        else:
            proof = json.loads((stage / "result.json").read_text())
            assert proof["commit"] == args.commit
            assert all(proof["browser"][key] == value for key, value in identity.items())
            if args.action == "deploy":
                deploy(stage, args.commit, release_modules, TABLES,
                       review_checks=CHECKS, backup_root=BACKUPS, minimum_tests=3)
            receipt = json.loads((stage / "deployed.json").read_text())
            assert receipt["commit"] == args.commit and modules(DATABASE)[MODULE] == receipt["versions"][MODULE]
            verify(Path(TARGET["config"]), DATABASE, get_user(TARGET["service"]), stage,
                   args.company_id, args.quality_check_id, live=True)
            print("NURSERY_QUALITY_VERIFIED", receipt["versions"], flush=True)


if __name__ == "__main__":
    main()
