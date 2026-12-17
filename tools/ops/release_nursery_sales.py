"""Certify nursery sales navigation and the Maquila link in Desarrollo."""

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


CHECKS = {"nursery_sales", "sale_manufacturing", "maquila_sale"}
TABLES = tuple(dict.fromkeys((*PROTECTED_TABLES, "sale_order_line", "mrp_production", "stock_move",
                             "step_nursery_custody", "step_nursery_service_bill")))


def verify(config, database, user, stage, company_id, sale_name, maquila_name, reported_maquila, *, exercise):
    source = f"""
from lxml import etree
from odoo.exceptions import UserError
from odoo.tools.safe_eval import safe_eval

company = env['res.company'].browse({company_id})
assert company.step_nursery_company
groups = (
    'step_nursery_operations.group_nursery_operator',
    'sales_team.group_sale_salesman',
    'mrp.group_mrp_user',
)
users = company.user_ids.filtered(lambda row: row.active and not row.share and row.id > 1)
for group in groups:
    users &= env.ref(group).users
assert users
review = env(user=users[0].id, su=False, context=dict(env.context, allowed_company_ids=company.ids))
visible = review['ir.ui.menu']._visible_menu_ids()
sales_menu = review.ref('step_nursery_operations.menu_nursery_sale_orders')
assert sales_menu.id in visible and sales_menu.parent_id == review.ref('step_nursery_operations.menu_nursery_planning')
action = sales_menu.action
assert action.res_model == 'sale.order'
assert action.views[:2] == [
    (review.ref('sale.view_order_tree').id, 'list'),
    (review.ref('sale.view_order_form').id, 'form'),
]
sales = review[action.res_model]
form = etree.fromstring(sales.get_view(view_id=action.views[1][0], view_type='form')['arch'])
assert form.xpath("//field[@name='order_line']") and form.xpath("//button[@name='action_view_mrp_production']")
domain = safe_eval(action.domain)
sale = sales.search(domain + [('name', '=', {sale_name!r}), ('company_id', '=', company.id)])
maquila = sales.search(domain + [('name', '=', {maquila_name!r}), ('company_id', '=', company.id)])
sale.ensure_one()
maquila.ensure_one()
assert not sales.search_count(domain + [('company_id.step_nursery_company', '=', False)])

manufacturing = review.ref('step_nursery_operations.menu_nursery_manufacturing')
assert manufacturing.id in visible
productions = review['mrp.production']
order = productions.browse(sale.action_view_mrp_production()['res_id'])
assert order == sale.mrp_production_ids
assert order.company_id == company and order.product_id == sale.order_line.product_id
assert order.move_dest_ids.sale_line_id.order_id == sale
assert order.step_is_nursery_manufacturing
manufacturing_domain = safe_eval(manufacturing.action.domain)
assert productions.search(manufacturing_domain + [('id', '=', order.id)]) == order
assert not productions.search_count([('id', '=', order.id), ('step_is_nursery_manufacturing', '=', False)])
form = etree.fromstring(productions.get_view(view_type='form')['arch'])
assert form.xpath("//page[@name='step_nursery_output']")

maquila_menu = review.ref('step_nursery_operations.menu_nursery_maquila_manufacturing')
assert maquila_menu.id in visible and maquila_menu.action.res_model == 'mrp.production'
assert maquila_menu.parent_id == review.ref('step_nursery_operations.menu_nursery_maquila')
maquila_domain = safe_eval(maquila_menu.action.domain)
for field in ('step_nursery_custody_id', 'step_nursery_maquila_sale_id'):
    assert form.xpath("//page[@name='step_nursery']//field[@name=$field]", field=field)
if {reported_maquila!r}:
    reported = productions.search([('company_id', '=', company.id), ('name', '=', {reported_maquila!r})])
    reported.ensure_one()
    assert reported.product_id.categ_id.step_nursery_maquila and reported.step_is_nursery_maquila
    assert productions.search(maquila_domain + [('id', '=', reported.id)]) == reported
    assert not productions.search(manufacturing_domain + [('id', '=', reported.id)])
    assert not productions.search(maquila_domain + [('id', '=', order.id)])
    assert form.xpath("//page[@name='step_nursery']//div[@role='alert'][contains(@invisible, 'step_is_nursery_maquila')]")
    print('NURSERY_MAQUILA_MENU_OK', reported.name, reported.state, bool(reported.step_nursery_custody_id), order.name)
line = maquila.order_line.filtered(lambda row: not row.display_type)
line.ensure_one()
recipe = review['mrp.bom']._bom_find(line.product_id, company_id=company.id, bom_type='normal')[line.product_id]
recipe.ensure_one()
assert recipe.company_id == company
custody = review['step.nursery.custody'].search([
    ('owner_id', '=', maquila.partner_id.id), ('company_id', '=', company.id),
    ('product_id', 'in', recipe.bom_line_ids.product_id.ids),
])
custody.ensure_one()
assert custody.available > 0
if {exercise!r}:
    draft = productions.create({{
        'company_id': company.id, 'product_id': line.product_id.id,
        'product_qty': line.product_uom_qty, 'product_uom_id': line.product_uom.id,
        'picking_type_id': maquila.warehouse_id.manu_type_id.id, 'bom_id': recipe.id,
    }})
    if {reported_maquila!r}:
        assert reported.product_id == draft.product_id and reported.bom_id == draft.bom_id
        assert productions.search(maquila_domain + [('id', '=', draft.id)]) == draft
        try:
            with env.cr.savepoint():
                draft.action_confirm()
        except UserError as error:
            assert 'semilla en custodia' in str(error)
        else:
            raise AssertionError('Maquila without custody was confirmed')
    draft.write({{'step_nursery_custody_id': custody.id, 'step_nursery_maquila_sale_id': maquila.id}})
    assert draft.state == 'draft' and draft.step_nursery_customer_id == maquila.partner_id
    assert draft.step_is_nursery_manufacturing and draft in maquila.step_nursery_maquila_production_ids
    assert productions.search(maquila_domain + [('id', '=', draft.id)]) == draft
    draft.action_confirm()
    seed = draft.move_raw_ids.filtered(lambda move: move.product_id == custody.product_id)
    seed.ensure_one()
    assert draft.state == 'confirmed' and seed.location_id == custody.location_id
    assert draft.step_nursery_maquila_sale_id == maquila
env.cr.rollback()
print('NURSERY_SALES_OK', sale.name, order.name, maquila.name, custody.lot_id.name)
"""
    log = stage / ("sales-copy.log" if exercise else "sales-live.log")
    output = odoo(config, database, user, ODOO, log, source)
    assert "NURSERY_SALES_OK" in output
    if reported_maquila:
        assert "NURSERY_MAQUILA_MENU_OK" in output
        print(output, end="", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("qa", "deploy", "verify"))
    parser.add_argument("commit")
    parser.add_argument("--company-id", type=int, required=True)
    parser.add_argument("--sale", required=True)
    parser.add_argument("--maquila", required=True)
    parser.add_argument("--reported-maquila")
    args = parser.parse_args()
    assert os.geteuid() == 0 and re.fullmatch(r"[a-f0-9]{40}", args.commit)
    assert TARGET["database"] == DATABASE and TARGET["role"] == "qa"
    root = BACKUP_ROOT.with_name("nursery-sales")
    root.mkdir(mode=0o711, exist_ok=True)
    run_id = "ns" + args.commit[:8]
    stage = root / ("nursery-dev_" + run_id)
    identity = {"company_id": args.company_id, "sale": args.sale, "maquila": args.maquila,
                "release_tool": file_hash(Path(__file__))}
    checks = CHECKS
    if args.reported_maquila:
        identity["reported_maquila"] = args.reported_maquila
        checks = CHECKS | {"maquila_menu"}
    scenario = (args.company_id, args.sale, args.maquila, args.reported_maquila)

    with open("/run/lock/steps-environments.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        assert_idle()
        if args.action == "qa":
            installed, _ = assert_versions(DATABASE, Path(__file__).resolve().parents[2], (MODULE,))

            def review(config, database, user, folder, _port):
                verify(config, database, user, folder, *scenario, exercise=True)
                assert modules(DATABASE) == installed
                return {"passed": sorted(checks), "source_modules": installed, **identity}

            check(run_id, commit=args.commit, upgrade_modules=(MODULE,), review=review,
                  protected_tables=TABLES, validation_root=root)
        else:
            proof = json.loads((stage / "result.json").read_text())
            assert proof["commit"] == args.commit
            assert all(proof["browser"][key] == value for key, value in identity.items())
            if args.action == "deploy":
                deploy(stage, args.commit, (MODULE,), TABLES, review_checks=checks, backup_root=root)
            receipt = json.loads((stage / "deployed.json").read_text())
            assert receipt["commit"] == args.commit and modules(DATABASE)[MODULE] == receipt["versions"][MODULE]
            verify(Path(TARGET["config"]), DATABASE, get_user(TARGET["service"]), stage, *scenario, exercise=False)
            print("NURSERY_SALES_VERIFIED", json.dumps(receipt), flush=True)


if __name__ == "__main__":
    main()
