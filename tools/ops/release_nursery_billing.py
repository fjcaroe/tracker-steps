"""Certify the maquila billing flow and nursery menu order in Desarrollo."""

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


ROOT = BACKUP_ROOT.with_name('nursery-billing')
TABLES = PROTECTED_TABLES + ('step_nursery_service_bill', 'step_nursery_tray_loan', 'stock_move')
CHECKS = {'planning_before_operations', 'maquila_sale_menu', 'maquila_billing_form'}


def inspect(config, db, user, stage, company_id, *, live, sale_id=None):
    source = f"""
from lxml import etree
from odoo.tools.safe_eval import safe_eval

company = env['res.company'].browse({company_id}).exists()
assert company and company.step_nursery_company
operators = env.ref('{MODULE}.group_nursery_operator').users & company.user_ids
operators = operators.filtered(lambda user: user.active and not user.share)
accounting = operators & env.ref('account.group_account_invoice').users
reviewer = accounting & env.ref('sales_team.group_sale_salesman').users
assert reviewer, 'Existing reviewer must have Nursery, Accounting and Sales access'
review = env(user=reviewer[0].id, su=False, context=dict(env.context, allowed_company_ids=company.ids))
menus = review['ir.ui.menu'].load_menus(False)
def menu(name):
    return review.ref('{MODULE}.menu_nursery_' + name)
primary = menus[menu('root').id]['children']
assert menu('planning').id in primary and menu('operations').id in primary
assert primary.index(menu('planning').id) < primary.index(menu('operations').id)
maquila = menus[menu('maquila').id]['children']
assert maquila[:4] == [menu(name).id for name in ('maquila_sales', 'custody', 'maquila_manufacturing', 'service_bill')]
action = menu('maquila_sales').action
assert action.res_model == 'sale.order'
sales = review[action.res_model]
domain = safe_eval(action.domain)
sales.search(domain, limit=1).read(['name'])
if {bool(sale_id)}:
    order = sales.search(domain + [('id', '=', {sale_id or 0})])
    assert order and order.company_id == company and order.state == 'sale'
    form = etree.fromstring(sales.get_view(view_type='form')['arch'])
    assert form.xpath('//field[@name="order_line"]')
    assert order.order_line.read(['product_id', 'product_uom_qty'])
    order.picking_ids.read(['state'])
    print('NURSERY_MAQUILA_SALE_FORM_OK')
billing = menu('service_bill').action
assert billing.res_model == 'step.nursery.service.bill'
arch = etree.fromstring(review[billing.res_model].get_view(view_type='form')['arch'])
for name in ('production_id', 'sale_order_id', 'shipment_ids', 'tray_balance', 'own_material_ids', 'billing_state'):
    assert arch.xpath('//field[@name=$name]', name=name), name
for name in ('action_create_invoice', 'action_create_material_sale', 'action_view_statement', 'action_view_trays'):
    assert arch.xpath('//button[@name=$name]', name=name), name
statement = review.ref('{MODULE}.view_maquila_statement_list')
ledger = etree.fromstring(review['account.move'].get_view(view_id=statement.id, view_type='list')['arch'])
assert ledger.xpath('//field[@name="amount_residual"]')
env.cr.rollback()
print('NURSERY_BILLING_MENU_FORM_OK', primary.index(menu('planning').id), primary.index(menu('operations').id))
"""
    log = stage / ('billing-live.log' if live else 'billing-copy.log')
    assert 'NURSERY_BILLING_MENU_FORM_OK' in odoo(config, db, user, ODOO, log, source)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('qa', 'deploy', 'verify'))
    parser.add_argument('commit')
    parser.add_argument('--company-id', type=int, required=True)
    parser.add_argument('--sale-id', type=int)
    args = parser.parse_args()
    assert os.geteuid() == 0 and re.fullmatch('[a-f0-9]{40}', args.commit)
    assert (TARGET['database'], TARGET['role'], TARGET['url']) == (DATABASE, 'qa', PORTAL)
    ROOT.mkdir(mode=0o711, exist_ok=True)
    run_id = 'bi' + args.commit[:8]
    stage = ROOT / ('nursery-dev_' + run_id)
    identity = {'company_id': args.company_id, 'release_tool': file_hash(Path(__file__))}
    if args.sale_id:
        identity['sale_id'] = args.sale_id
    names = (MODULE,)
    with open('/run/lock/steps-environments.lock', 'a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        assert_idle()
        if args.action == 'qa':
            installed, _ = assert_versions(DATABASE, HERE.parents[1], names)

            def review(config, db, user, folder, _port):
                inspect(config, db, user, folder, args.company_id, live=False, sale_id=args.sale_id)
                assert modules(DATABASE) == installed
                return {'passed': sorted(CHECKS), 'source_modules': installed, **identity}

            check(run_id, commit=args.commit, upgrade_modules=names, review=review,
                  protected_tables=TABLES, validation_root=ROOT)
            return
        proof = json.loads((stage / 'result.json').read_text())
        assert proof['commit'] == args.commit and all(proof['browser'][key] == val for key, val in identity.items())
        if args.action == 'deploy':
            deploy(stage, args.commit, names, TABLES, review_checks=CHECKS, backup_root=ROOT)
        receipt = json.loads((stage / 'deployed.json').read_text())
        assert receipt['commit'] == args.commit and modules(DATABASE)[MODULE] == receipt['versions'][MODULE]
        inspect(Path(TARGET['config']), DATABASE, get_user(TARGET['service']), stage, args.company_id, live=True, sale_id=args.sale_id)
        print('NURSERY_BILLING_VERIFIED', receipt['versions'], flush=True)


if __name__ == '__main__':
    main()
