"""Certify and publish nursery stage output capture in Desarrollo."""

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


TABLES = PROTECTED_TABLES + ("product_template", "step_nursery_event", "stock_valuation_layer")
CHECKS = {"manufacturing_menu", "product_form", "recipe_form", "workorder_form", "stage_output_capture",
          "stage_output_inventory", "stage_output_immediate_consumption"}


def verify(config, database, user, stage, company_id, *, live):
    source = f"""
from lxml import etree
from odoo import Command
from odoo.tools.safe_eval import safe_eval

company = env['res.company'].browse({company_id}).exists()
assert company.step_nursery_company
operators = env.ref('{MODULE}.group_nursery_operator').users & env.ref('mrp.group_mrp_manager').users
reviewer = (operators & company.user_ids).filtered(lambda u: u.active and not u.share)[:1]
assert reviewer
review = env(user=reviewer.id, su=False, context=dict(env.context, allowed_company_ids=company.ids))
menu = review.ref('{MODULE}.menu_nursery_manufacturing')
assert menu.id in review['ir.ui.menu']._visible_menu_ids()
orders = review[menu.action.res_model].search(safe_eval(menu.action.domain) + [('company_id', '=', company.id),
    ('state', 'not in', ('done', 'cancel')), ('workorder_ids', '!=', False), ('product_id.default_code', '=', 'PT020')])
order = orders.workorder_ids.filtered(lambda wo: wo.operation_id and wo.state not in ('done', 'cancel'))[:1]
assert order, 'An open nursery work order is required'
template = order.production_id.product_id.product_tmpl_id
product_form = etree.fromstring(template.get_view(view_type='form')['arch'])
assert product_form.xpath("//page[@name='nursery_stage_output']//field[@name='step_nursery_raw_output']")
assert product_form.xpath("//page[@name='nursery_stage_output']//field[@name='step_nursery_wip_output']")
operation = order.operation_id
recipe_form = etree.fromstring(operation.get_view(view_type='form')['arch'])
assert recipe_form.xpath("//field[@name='step_nursery_output_product_id']")
view_id = review.ref('mrp.mrp_production_workorder_form_view_inherit').id
work_form = etree.fromstring(order.get_view(view_id=view_id, view_type='form')['arch'])
assert work_form.xpath("//page[@name='nursery_stage_output']//field[@name='step_nursery_stage_output_ids']")
assert work_form.xpath("//page[@name='nursery_stage_output']//button[@name='action_step_nursery_output_inventory']")
assert work_form.xpath("//page[@name='nursery_stage_output']//button[@name='action_step_nursery_output_consume']")
consume_form = etree.fromstring(review['step.nursery.output.consume'].get_view(view_type='form')['arch'])
assert consume_form.xpath("//field[@name='quantity']")
assert consume_form.xpath("//button[@name='action_consume']")
if not {live!r}:
    operation = operation.sudo().with_company(company)
    cycles = operation.step_nursery_cycle_ids
    if not cycles:
        cycle = review['step.nursery.cycle'].sudo().search([('company_id', '=', company.id)], limit=1)
        assert cycle
        cycle.operation_ids = operation
        cycles = cycle
    species = cycles.species_id | order.production_id.step_nursery_plan_ids.cycle_id.species_id
    kg = review.ref('uom.product_uom_kgm')
    product = review['product.product'].sudo().create({{
        'name': 'Verificación de producción intermedia', 'company_id': company.id, 'is_storable': True,
        'uom_id': kg.id, 'uom_po_id': kg.id, 'step_nursery_raw_output': True,
        'step_nursery_output_species_ids': [Command.set(species.ids)],
    }})
    operation.step_nursery_output_product_id = product
    order.with_context(default_kind='stage_output').write({{'step_nursery_stage_output_ids': [
        Command.create({{'quantity': 500, 'step_nursery_output_shift': 1, 'step_nursery_output_hours': 4}}),
        Command.create({{'quantity': 1100, 'step_nursery_output_shift': 1, 'step_nursery_output_hours': 8}}),
    ]}})
    output = order.step_nursery_stage_output_ids.filtered(lambda line: line.material_id == product)
    assert output.uom_id == kg and sum(output.mapped('quantity')) == 1600
    assert not order.production_id.move_finished_ids.filtered(lambda move: move.product_id == product)
    component = review['product.product'].sudo().create({{
        'name': 'Componente de verificación de sustrato', 'company_id': company.id, 'is_storable': True,
        'uom_id': kg.id, 'uom_po_id': kg.id, 'standard_price': 2,
    }})
    review['mrp.bom'].sudo().create({{
        'product_tmpl_id': product.product_tmpl_id.id, 'company_id': company.id,
        'product_qty': 1, 'product_uom_id': kg.id,
        'bom_line_ids': [Command.create({{'product_id': component.id, 'product_qty': 1}})],
    }})
    for event in output:
        action = event.action_step_nursery_output_inventory()
        native = review['mrp.production'].browse(action['res_id'])
        assert event.action_step_nursery_output_inventory()['res_id'] == native.id
        assert native.location_dest_id == order.production_id.location_dest_id
        review['stock.quant'].sudo()._update_available_quantity(component, native.location_src_id, event.quantity)
        native.action_confirm()
        native.action_assign()
        native.qty_producing = event.quantity
        native.move_raw_ids.picked = True
        native.button_mark_done()
        assert native.state == 'done'
        assert sum(native.move_finished_ids.stock_valuation_layer_ids.mapped('quantity')) == event.quantity
    assert review['stock.quant']._get_available_quantity(product, order.production_id.location_dest_id) == 1600
    for event in output:
        consume_action = event.action_step_nursery_output_consume()
        wizard = review[consume_action['res_model']].with_context(**consume_action['context']).create({{
            'quantity': event.quantity - 200 if event.quantity == 500 else event.quantity,
        }})
        wizard.action_consume()
        wizard.action_consume()
        assert len(event.step_nursery_output_consumption_ids) == 1
        assert wizard.consumption_move_id.state == 'done'
        assert wizard.consumption_move_id.workorder_id == order
    assert sum(output.mapped('step_nursery_output_consumed_qty')) == 1400
    assert review['stock.quant']._get_available_quantity(product, order.production_id.location_dest_id) == 200
    assert not order.production_id.move_finished_ids.filtered(lambda move: move.product_id == product)
env.cr.rollback()
print('NURSERY_STAGE_OUTPUT_VERIFIED', order.id)
"""
    log = stage / ("stage-output-live.log" if live else "stage-output-copy.log")
    assert "NURSERY_STAGE_OUTPUT_VERIFIED" in odoo(config, database, user, ODOO, log, source)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("qa", "deploy", "verify"))
    parser.add_argument("commit")
    parser.add_argument("--company-id", type=int, required=True)
    args = parser.parse_args()
    assert os.geteuid() == 0 and re.fullmatch(r"[a-f0-9]{40}", args.commit)
    assert (TARGET["database"], TARGET["role"], TARGET["url"]) == (DATABASE, "qa", PORTAL)
    assert os.path.ismount("/srv/odoo-data")
    validation = BACKUP_ROOT.with_name("nursery-stage-output-validation")
    validation.mkdir(mode=0o711, exist_ok=True)
    run_id = "so" + args.commit[:8]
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
            return

        proof = json.loads((stage / "result.json").read_text())
        assert proof["commit"] == args.commit and all(proof["browser"][key] == value for key, value in identity.items())
        if args.action == "deploy":
            BACKUP_ROOT.mkdir(mode=0o700, exist_ok=True)
            deploy(stage, args.commit, release_modules, TABLES, review_checks=CHECKS, backup_root=BACKUP_ROOT)
        receipt = json.loads((stage / "deployed.json").read_text())
        assert receipt["commit"] == args.commit and modules(DATABASE)[MODULE] == receipt["versions"][MODULE]
        verify(Path(TARGET["config"]), DATABASE, get_user(TARGET["service"]), stage, args.company_id, live=True)
        print("NURSERY_STAGE_OUTPUT_VERIFIED", receipt["versions"], flush=True)


if __name__ == "__main__":
    main()
