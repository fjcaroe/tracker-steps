"""Certify the nursery sales validation against the reported form in Desarrollo."""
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


CHECKS = {"sale_menu", "sale_form", "generic_stock_validation"}


def verify(config, database, user, stage, order_id, product_code, *, live):
    source = f"""
from lxml import etree
from odoo.exceptions import ValidationError

sale = env['sale.order'].browse({order_id}).exists()
assert sale and sale.company_id.step_nursery_company
company = sale.company_id
reviewers = company.user_ids & env.ref('step_nursery_operations.group_nursery_operator').users
reviewers &= env.ref('sales_team.group_sale_salesman').users
reviewer = reviewers.filtered(lambda user: user.active and not user.share)[:1]
assert reviewer
review = env(user=reviewer.id, su=False, context=dict(env.context, allowed_company_ids=company.ids))
sale = sale.with_env(review)
sale.check_access('read')
menus = review['ir.ui.menu'].search([('id', 'in', list(review['ir.ui.menu']._visible_menu_ids()))])
assert menus.filtered(lambda menu: menu.action and menu.action._name == 'ir.actions.act_window' and menu.action.res_model == 'sale.order')
form = etree.fromstring(sale.get_view(view_id=review.ref('sale.view_order_form').id, view_type='form')['arch'])
assert form.xpath("//field[@name='step_nursery_generic_order']")
assert form.xpath("//field[@name='step_nursery_use_generic_stock']")
product = review['product.product'].search([('default_code', '=', {product_code!r}), '|', ('company_id', '=', company.id), ('company_id', '=', False)], limit=1)
assert product and product.is_storable and product.tracking == 'lot'
assert sale.warehouse_id.delivery_steps == 'ship_only'
values = {{'product_id': product.id, 'order_id': sale.id, 'product_uom': product.uom_id.id,
           'price_unit': 1200, 'product_uom_qty': 1000, 'step_nursery_use_generic_stock': True}}
try:
    if {live!r}:
        sample = review['sale.order'].new({{'company_id': company.id, 'warehouse_id': sale.warehouse_id.id,
            'partner_id': sale.partner_id.id, 'step_nursery_generic_order': True}})
        line = review['sale.order.line'].new(values)
        line.order_id = sample
        line._check_generic_stock_route()
    else:
        with env.cr.savepoint():
            assert sale.state == 'draft' and sale.step_nursery_generic_order
            review['sale.order.line'].create(values)
except ValidationError as exc:
    message = str(exc)
    assert 'desmarque Abastecer desde producción genérica' in message and 'desmarque Producción genérica en el pedido' in message, message
    assert product.display_name in message, message
else:
    raise AssertionError('The conflicting selections were not rejected')
print('NURSERY_SALE_VALIDATION_OK', sale.id, product.id, message)
env.cr.rollback()
"""
    log = stage / ("sale-validation-live.log" if live else "sale-validation-copy.log")
    output = odoo(config, database, user, ODOO, log, source)
    line, = (line for line in output.splitlines() if line.startswith("NURSERY_SALE_VALIDATION_OK"))
    print(line, flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("qa", "deploy", "verify"))
    parser.add_argument("commit")
    parser.add_argument("--order-id", type=int, required=True)
    parser.add_argument("--product-code", required=True)
    args = parser.parse_args()
    assert os.geteuid() == 0 and re.fullmatch(r"[a-f0-9]{40}", args.commit)
    assert (TARGET["database"], TARGET["role"], TARGET["url"]) == (DATABASE, "qa", PORTAL)
    assert os.path.ismount("/srv/odoo-data")
    validation = BACKUP_ROOT.with_name("nursery-sale-validation")
    validation.mkdir(mode=0o711, exist_ok=True)
    run_id = "sv" + args.commit[:8]
    stage = validation / ("nursery-dev_" + run_id)
    release_modules = (MODULE,)
    identity = {"order_id": args.order_id, "product_code": args.product_code,
                "tool_sha256": file_hash(Path(__file__))}
    with open("/run/lock/steps-environments.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        assert_idle()
        if args.action == "qa":
            installed, _ = assert_versions(DATABASE, HERE.parents[1], release_modules)

            def review(config, database, user, work, _port):
                verify(config, database, user, work, args.order_id, args.product_code, live=False)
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
               args.order_id, args.product_code, live=True)
        print("NURSERY_SALE_RELEASE_VERIFIED", receipt["versions"], flush=True)


if __name__ == "__main__":
    main()
