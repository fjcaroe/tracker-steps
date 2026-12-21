"""Certify nursery BPA applications and field books in Desarrollo."""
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


CHECKS = {"bpa_configuration", "foliar_menu_and_form", "foliar_workorder", "field_book_form"}
PROTECTED_TABLES = PROTECTED_TABLES + (
    "step_agriculture_application", "step_agriculture_application_product",
    "step_agriculture_irrigation", "step_agriculture_irrigation_water", "step_agriculture_irrigation_product",
)


def verify(config, database, user, stage, company_id, *, live):
    source = f"""
from lxml import etree
from odoo import fields

company = env['res.company'].browse({company_id}).exists()
assert company and company.step_nursery_company
operators = company.user_ids & env.ref('step_nursery_operations.group_nursery_operator').users
managers = operators & env.ref('step_nursery_operations.group_nursery_manager').users
operator = operators.filtered(lambda u: u.active and not u.share)[:1]
manager = managers.filtered(lambda u: u.active and not u.share)[:1]
assert operator and manager, 'Existing nursery users are required'
review = env(user=operator.id, su=False, context=dict(env.context, allowed_company_ids=company.ids))
visible = review['ir.ui.menu']._visible_menu_ids()
for name in ('menu_nursery_foliar', 'menu_nursery_field_book', 'menu_nursery_fertigation'):
    assert review.ref('step_nursery_operations.' + name).id in visible
admin = env(user=manager.id, su=False, context=dict(env.context, allowed_company_ids=company.ids))
configuration = admin.ref('step_nursery_operations.menu_nursery_bpa_config')
visible_config = admin['ir.ui.menu']._visible_menu_ids()
assert configuration.id in visible_config
assert len(configuration.child_id) == 6
for menu in configuration.child_id:
    assert menu.id in visible_config
    model = admin[menu.action.res_model]
    model.check_access('read')
    model.get_views(menu.action.views, options={{'action_id': menu.action.id}})
foliar = review['step.agriculture.application']
action = review.ref('step_nursery_operations.action_nursery_foliar')
form = etree.fromstring(foliar.get_views(action.views, options={{'action_id': action.id}})['views']['form']['arch'])
assert form.xpath("//button[@name='action_nursery_execute_foliar']")
for name in ('step_nursery_workorder_id', 'step_nursery_bench_id', 'product_ids', 'step_nursery_reentry_until'):
    assert form.xpath("//field[@name=$name]", name=name), name
order_form = review['mrp.workorder'].get_view(view_id=review.ref('mrp.mrp_production_workorder_form_view_inherit').id, view_type='form')['arch']
assert 'step_nursery_foliar_ids' in order_form
book = review['step.nursery.field.book']
book_action = review.ref('step_nursery_operations.action_nursery_field_book')
architecture = book.get_view(view_id=book_action.view_id.id, view_type='form')['arch']
assert 'action_export' in architecture
for kind in ('fertigation', 'foliar'):
    report = book.new({{'company_id': company.id, 'date_from': fields.Date.today().replace(day=1), 'date_to': fields.Date.today(), 'book':kind}})
    report._check_book_access()
    headings, rows = report._fertigation_data() if kind == 'fertigation' else report._foliar_data()
    assert 'Orden de trabajo' in headings and 'Fecha aplicación' in headings
    assert all(len(row) == len(headings) for row in rows)
print('NURSERY_BPA_UI_OK', company.id)
env.cr.rollback()
"""
    log = stage / ("nursery-bpa-live.log" if live else "nursery-bpa-copy.log")
    output = odoo(config, database, user, ODOO, log, source)
    assert "NURSERY_BPA_UI_OK" in output
    print("NURSERY_BPA_UI_OK", company_id, flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("qa", "deploy", "verify"))
    parser.add_argument("commit")
    parser.add_argument("--company-id", type=int, required=True)
    args = parser.parse_args()
    assert os.geteuid() == 0 and re.fullmatch(r"[a-f0-9]{40}", args.commit)
    assert (TARGET["database"], TARGET["role"], TARGET["url"]) == (DATABASE, "qa", PORTAL)
    assert os.path.ismount("/srv/odoo-data")
    validation = BACKUP_ROOT.with_name("nursery-bpa-validation")
    validation.mkdir(mode=0o711, exist_ok=True)
    run_id = "bp" + args.commit[:8]
    stage = validation / ("nursery-dev_" + run_id)
    release_modules = (MODULE,)
    identity = {"company_id": args.company_id,
                "tool_sha256": file_hash(Path(__file__))}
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
                  protected_tables=PROTECTED_TABLES, validation_root=validation)
            return
        proof = json.loads((stage / "result.json").read_text())
        assert proof["commit"] == args.commit
        assert all(proof["browser"][key] == value for key, value in identity.items())
        if args.action == "deploy":
            BACKUP_ROOT.mkdir(mode=0o700, exist_ok=True)
            deploy(stage, args.commit, release_modules, PROTECTED_TABLES,
                   review_checks=CHECKS, backup_root=BACKUP_ROOT)
        receipt = json.loads((stage / "deployed.json").read_text())
        assert receipt["commit"] == args.commit and modules(DATABASE)[MODULE] == receipt["versions"][MODULE]
        verify(Path(TARGET["config"]), DATABASE, get_user(TARGET["service"]), stage,
               args.company_id, live=True)
        print("NURSERY_BPA_RELEASE_VERIFIED", receipt["versions"], flush=True)


if __name__ == "__main__":
    main()
