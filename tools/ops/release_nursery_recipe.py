"""Certify the native Nursery recipe selector from its usual menu in Desarrollo."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import re

from release_nursery_review import (
    BACKUP_ROOT, DATABASE, MODULE, ODOO, PROTECTED_TABLES, TARGET, assert_idle,
    assert_versions, check, deploy, file_hash, get_user, modules, odoo,
)


CHECKS = {"nursery_recipe_component", "fruit_bom_form"}
TABLES = tuple(dict.fromkeys((*PROTECTED_TABLES, "mrp_bom", "mrp_bom_line")))


def verify(config, database, user, stage, company_id, *, exercise):
    source = f"""
from lxml import etree
from odoo import Command
from odoo.tools.safe_eval import safe_eval

company = env['res.company'].browse({company_id}).exists()
assert company.step_nursery_company
managers = company.user_ids & env.ref('mrp.group_mrp_manager').users
user = managers.filtered(lambda item: item.id > 1 and item.active and not item.share)[:1]
assert user
review = env(user=user.id, su=False, context=dict(env.context, allowed_company_ids=company.ids))
menu = review.ref('step_nursery_operations.menu_nursery_recipes')
assert menu.id in review['ir.ui.menu']._visible_menu_ids()
action = menu.action
assert action.res_model == 'mrp.bom'
assert action.views[:2] == [
    (review.ref('mrp.mrp_bom_tree_view').id, 'list'),
    (review.ref('mrp.mrp_bom_form_view').id, 'form'),
]
boms = review[action.res_model].with_context(lang='en_US')
form = etree.fromstring(boms.get_view(view_id=dict((t, i) for i, t in action.views)['form'], view_type='form')['arch'])
selector, = form.xpath("//page[@name='components']//field[@name='bom_line_ids']/list/field[@name='product_id']")
assert 'step_export_packaging_category_id' not in (selector.get('domain') or '')
bom = boms.search(safe_eval(action.domain) + [
    ('company_id', '=', company.id), ('code', '=', 'PILV-PT002'),
    ('product_tmpl_id.name', '=', 'Maquila almácigos lechuga 200'),
])
bom.ensure_one()
bom.check_access('write')
products = review['product.product']
candidates = products.name_search('FERT2', args=[
    '|', ('company_id', '=', False), ('company_id', '=', company.id),
])
component = products.browse([product_id for product_id, _ in candidates]).filtered(
    lambda product: product.default_code == 'FERT2' and product.company_id == company,
)
component.ensure_one()
if {exercise!r}:
    added = bom.bom_line_ids
    bom.write({{'bom_line_ids': [Command.create({{'product_id': component.id, 'product_qty': 1}})]}})
    bom.invalidate_recordset()
    line = bom.bom_line_ids - added
    line.ensure_one()
    assert line.product_id == component and line.product_qty == 1 and line.product_uom_id == component.uom_id

fruit = review.ref('step_export.action_export_fruit_bom')
fruit_view = review.ref('step_export.view_export_fruit_bom_form')
assert (fruit_view.id, 'form') in fruit.views
fruit_form = etree.fromstring(boms.get_view(view_id=fruit_view.id, view_type='form')['arch'])
assert 'step_export_packaging_category_id' in fruit_form.xpath(
    "//field[@name='bom_line_ids']/list/field[@name='product_id']"
)[0].get('domain', '')

env.cr.rollback()
print('NURSERY_RECIPE_COMPONENT_OK')
"""
    log = stage / ("recipe-copy.log" if exercise else "recipe-live.log")
    assert "NURSERY_RECIPE_COMPONENT_OK" in odoo(config, database, user, ODOO, log, source)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("qa", "deploy", "verify"))
    parser.add_argument("commit")
    parser.add_argument("--company-id", type=int, required=True)
    args = parser.parse_args()
    assert os.geteuid() == 0 and re.fullmatch(r"[a-f0-9]{40}", args.commit)
    assert TARGET["database"] == DATABASE and TARGET["role"] == "qa"
    root = BACKUP_ROOT.with_name("nursery-recipe")
    root.mkdir(mode=0o711, exist_ok=True)
    run_id = "rc" + args.commit[:8]
    stage = root / ("nursery-dev_" + run_id)
    identity = {"company_id": args.company_id, "release_tool": file_hash(Path(__file__))}

    with open("/run/lock/steps-environments.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        assert_idle()
        if args.action == "qa":
            modules_before, _ = assert_versions(DATABASE, Path(__file__).resolve().parents[2], (MODULE,))

            def review(config, database, user, folder, _port):
                verify(config, database, user, folder, args.company_id, exercise=True)
                assert modules(DATABASE) == modules_before
                return {"passed": sorted(CHECKS), "source_modules": modules_before, **identity}

            check(run_id, commit=args.commit, upgrade_modules=(MODULE,), review=review,
                  protected_tables=TABLES, validation_root=root)
        else:
            proof = json.loads((stage / "result.json").read_text())
            assert proof["commit"] == args.commit
            assert all(proof["browser"][key] == value for key, value in identity.items())
            if args.action == "deploy":
                deploy(stage, args.commit, (MODULE,), TABLES, review_checks=CHECKS, backup_root=root)
            receipt = json.loads((stage / "deployed.json").read_text())
            assert receipt["commit"] == args.commit and modules(DATABASE)[MODULE] == receipt["versions"][MODULE]
            verify(Path(TARGET["config"]), DATABASE, get_user(TARGET["service"]), stage,
                   args.company_id, exercise=False)
            print("NURSERY_RECIPE_VERIFIED", json.dumps(receipt), flush=True)


if __name__ == "__main__":
    main()
