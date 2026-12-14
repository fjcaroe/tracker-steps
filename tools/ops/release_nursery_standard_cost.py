"""Release the nursery standard cost for manufacturing in Desarrollo."""

import argparse
import fcntl
import json
import os
from pathlib import Path
import re

from release_nursery_navigation import TABLES
from release_nursery_review import (
    BACKUP_ROOT, DATABASE, HERE, MODULE, ODOO, PORTAL, TARGET,
    assert_idle, assert_versions, check, deploy, file_hash, get_user, modules, odoo,
)


CHECKS = {"component_costs", "recipe_stage_cost", "workorder_standard_cost", "manufacturing_total"}


def verify(config, database, user, stage, company_id, *, live):
    source = f"""
from lxml import etree
from odoo.tools import float_compare

company = env['res.company'].browse({company_id}).exists()
assert company.step_nursery_company
operators = env.ref('mrp.group_mrp_manager').users & env.ref('{MODULE}.group_nursery_operator').users
reviewer = (operators & company.user_ids).filtered(lambda u: u.active and not u.share)[:1]
assert reviewer
review = env(user=reviewer.id, su=False, context=dict(env.context, allowed_company_ids=company.ids))
menu = review.ref('{MODULE}.menu_nursery_manufacturing')
assert menu.id in review['ir.ui.menu']._visible_menu_ids() and menu.action.res_model == 'mrp.production'
mo = review[menu.action.res_model].search([('company_id', '=', company.id),
    ('state', 'not in', ['done', 'cancel']), ('workorder_ids', '!=', False), ('move_raw_ids', '!=', False),
    ('product_id.default_code', '=', 'PT020')], limit=1)
assert mo and mo.step_is_nursery_manufacturing and mo.step_nursery_standard_trays
component = mo.move_raw_ids.filtered(lambda move: move.state != 'cancel' and move.product_uom_qty > 0)[:1]
workorder = mo.workorder_ids.filtered(lambda order: order.state != 'cancel' and order.operation_id)[:1]
assert component and workorder
form = etree.fromstring(mo.get_view(view_type='form')['arch'])
for field in ('step_nursery_catalog_cost', 'step_nursery_standard_unit_cost', 'step_nursery_standard_component_total'):
    assert form.xpath("//field[@name='move_raw_ids']/list/field[@name=$field]", field=field)
assert form.xpath("//page[@name='step_nursery_output']//field[@name='step_nursery_standard_tray_cost']")
work_view = review.ref('{MODULE}.view_nursery_manufacturing_workorder_list')
work_form = etree.fromstring(workorder.get_view(view_id=work_view.id, view_type='list')['arch'])
for field in ('step_nursery_standard_tray_cost', 'step_nursery_standard_stage_total'):
    assert work_form.xpath("//list/field[@name=$field]", field=field)
recipe = etree.fromstring(workorder.operation_id.get_view(view_type='form')['arch'])
assert recipe.xpath("//field[@name='step_nursery_standard_tray_cost']")
if not {live!r}:
    workorder.operation_id.step_nursery_standard_tray_cost = 6.5
    component.step_nursery_standard_unit_cost = 7
    assert component.step_nursery_standard_component_total == component.product_uom_qty * 7
    assert workorder.step_nursery_standard_stage_total == mo.step_nursery_standard_trays * 6.5
    component.step_nursery_standard_unit_cost = 0
    assert component.step_nursery_standard_component_total == 0
materials = sum(mo.move_raw_ids.filtered(lambda move: move.state != 'cancel').mapped('step_nursery_standard_component_total'))
stages = sum(mo.workorder_ids.filtered(lambda order: order.state != 'cancel').mapped('step_nursery_standard_stage_total'))
assert mo.company_id.currency_id.compare_amounts(mo.step_nursery_standard_total, materials + stages) == 0
price_digits = env['decimal.precision'].precision_get('Product Price')
assert float_compare(mo.step_nursery_standard_tray_cost, (materials + stages) / mo.step_nursery_standard_trays,
                     precision_digits=price_digits) == 0
env.cr.rollback()
print('NURSERY_STANDARD_COST_VERIFIED', mo.id)
"""
    log = stage / ("standard-cost-live.log" if live else "standard-cost-copy.log")
    output = odoo(config, database, user, ODOO, log, source)
    line, = (line for line in output.splitlines() if line.startswith("NURSERY_STANDARD_COST_VERIFIED "))
    if live:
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
    validation = BACKUP_ROOT.with_name("nursery-standard-validation")
    validation.mkdir(mode=0o711, exist_ok=True)
    run_id = "ns" + args.commit[:8]
    stage = validation / ("nursery-dev_" + run_id)
    release_modules = (MODULE,)
    identity = {"company_id": args.company_id, "tool_sha256": file_hash(Path(__file__))}
    with open("/run/lock/steps-environments.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        assert_idle()
        if args.action == "qa":
            installed, _ = assert_versions(DATABASE, HERE.parents[1], release_modules)

            def review(config, db, user, work, _port):
                verify(config, db, user, work, args.company_id, live=False)
                assert modules(DATABASE) == installed
                return {"passed": sorted(CHECKS), "source_modules": installed, **identity}

            check(run_id, commit=args.commit, upgrade_modules=release_modules, review=review,
                  protected_tables=TABLES, validation_root=validation)
        else:
            proof = json.loads((stage / "result.json").read_text())
            assert proof["commit"] == args.commit
            assert all(proof["browser"][key] == value for key, value in identity.items())
            if args.action == "deploy":
                deploy(stage, args.commit, release_modules, TABLES, review_checks=CHECKS, backup_root=BACKUP_ROOT)
            receipt = json.loads((stage / "deployed.json").read_text())
            assert receipt["commit"] == args.commit and modules(DATABASE)[MODULE] == receipt["versions"][MODULE]
            verify(Path(TARGET["config"]), DATABASE, get_user(TARGET["service"]), stage, args.company_id, live=True)


if __name__ == "__main__":
    main()
