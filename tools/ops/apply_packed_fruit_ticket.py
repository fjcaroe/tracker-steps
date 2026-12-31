"""Apply a certified, explicitly scoped native Packed receipt or billing correction in Cerro."""
import argparse
import configparser
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess

from manage_management import tree_hash
from move_ecoplantas_to_development import odoo


PROBE = """
import json
from odoo.addons.step_producer_advances.claims import source_rows

def require(condition, message):
    if not condition:
        raise ValueError(message)

require(env.cr.dbname == 'CERRO_EL_PLOMO', 'Unexpected active database')
version = env['ir.module.module'].search([('name', '=', 'step_packing_producer_change')]).latest_version
require(version == VERSION, 'Unexpected installed module version')
order = env['purchase.order'].browse(PLAN['draft']).exists()
require(len(order) == 1 and order.name == PLAN['draft_name'], 'Different proforma')
company = order.company_id
require(company.id == PLAN['company'], 'Different company')
members = (company.user_ids & env.ref('stock.group_stock_manager').users & env.ref('account.group_account_user').users).filtered(
    lambda u: u.active and not u.share and u.id != 1
    and (u._step_application_levels() or {'packing': 2}).get('packing', 0) >= 2)
require(bool(members), 'No existing authorized Packing and accounting profile')
scoped = scoped_existing_user_environment(env, members[:1].id, company)
scoped = scoped(context=dict(scoped.context, tracking_disable=True, mail_notrack=True,
                              mail_create_nosubscribe=True, mail_notify_force_send=False,
                              mail_auto_subscribe_no_notify=True))
order = order.with_env(scoped)
require(order.state == 'draft' and order.step_fruit_state == 'draft' and not order.invoice_ids, 'Proforma no longer an unbilled draft')
rows = source_rows(order)
require(len(rows) == PLAN['rows_before'] and abs(order.amount_untaxed - PLAN['net_before']) < 0.01,
        'The reviewed proforma changed; re-read the customer case')
counts = {model: env[model].sudo().search_count([]) for model in ('mail.mail', 'mail.notification', 'account.move')}
if TICKET == 399:
    receipt = scoped['stock.picking'].browse(PLAN['receipt']).exists()
    other = scoped['stock.picking'].browse(PLAN['other_receipt']).exists()
    require(receipt.name == PLAN['receipt_name'] and other.name == PLAN['other_name'] and receipt.company_id == company
            and receipt.state == 'done' and other.state == 'done'
            and receipt.fruit_guide_number == other.fruit_guide_number == PLAN['guide'],
            'Receipt identity or state changed')
    require(not receipt.step_fruit_reversal_id, 'Receipt already reversed; verify rather than repeat')
    tags = receipt.fruit_tag_line_ids.package_id
    require(tags.ids == PLAN['tags'] and abs(sum(receipt.fruit_tag_line_ids.mapped('kilos')) - PLAN['kilos']) < 0.005, 'Different fruit tags')
    require(abs(sum(tags.quant_ids.mapped('quantity')) - PLAN['quantity']) < 0.005, 'Inventory changed')
    original_moves = receipt.move_line_ids.read(['quantity','product_id','owner_id','result_package_id','lot_id'])
    other_moves = other.move_line_ids.read(['quantity','product_id','owner_id','result_package_id','lot_id'])
    keep = [row for row in rows if row['tag_id'] not in tags.ids]
    require(len(rows) - len(keep) == len(tags), 'Proforma sources changed')
    action = receipt.action_step_cancel_packed_receipt()
    wizard = scoped[action['res_model']].with_context(action['context']).create({'reason': PLAN['reason']})
    wizard.action_apply()
    reversed_picking = receipt.step_fruit_reversal_id
    require(reversed_picking.state == 'done' and reversed_picking.return_id == receipt
            and not tags.quant_ids.filtered(lambda quant: quant.quantity or quant.reserved_quantity)
            and tags.step_tag_state == 'void', 'Stock was not fully reversed')
    require(receipt.move_line_ids.read(['quantity','product_id','owner_id','result_package_id','lot_id']) == original_moves,
            'Original receipt movements changed')
    require(other.move_line_ids.read(['quantity','product_id','owner_id','result_package_id','lot_id']) == other_moves,
            'The retained receipt changed')
    require(source_rows(order) == keep and order.currency_id.is_zero(order.amount_untaxed - PLAN['net_after']),
            'Draft sources or amount differ from certified result')
    detail = {'receipt': receipt.name, 'return': reversed_picking.name, 'other_receipt': other.name,
              'tag_state': tags.step_tag_state, 'kilos_removed': PLAN['kilos'], 'stock_removed': PLAN['quantity']}
else:
    original = scoped['stock.picking'].browse(PLAN['original']).exists()
    raw = scoped['stock.picking'].browse(PLAN['converted']).exists()
    require(original.name == PLAN['original_name'] and raw.name == PLAN['converted_name']
            and raw.step_packed_conversion_of_id == original and original.company_id == raw.company_id == company,
            'Conversion identity changed')
    old_tags, raw_tags = original.fruit_tag_line_ids.package_id, raw.fruit_tag_line_ids.package_id
    require(len(old_tags) == len(raw_tags) == PLAN['tags'] and old_tags._step_converted_raw_tags(company) == raw_tags,
            'Conversion sources changed')
    old_moves = original.move_line_ids.read(['quantity','product_id','owner_id','result_package_id','lot_id'])
    raw_moves = raw.move_line_ids.read(['quantity','product_id','owner_id','result_package_id','lot_id'])
    keep = [row for row in rows if row['tag_id'] not in old_tags.ids + raw_tags.ids]
    advances = scoped['purchase.order'].search([('step_advance_proforma','=',True),('step_fruit_state','!=','cancel'),
                                                 ('step_fruit_tag_ids','in',old_tags.ids)])
    advance_before = advances.read(['amount_untaxed','amount_total','step_fruit_tag_ids','step_fruit_state'])
    order.action_step_update_converted_fruit()
    after = source_rows(order)
    affected = [row for row in after if row['tag_id'] in raw_tags.ids]
    require(len(affected) == PLAN['tags'] and all(row['receipt_id'] == raw.id for row in affected)
            and abs(sum(row['quantity'] for row in affected) - PLAN['kilos']) < 0.005
            and not order.step_fruit_tag_ids & old_tags, 'Wrong converted sources')
    require([row for row in after if row['tag_id'] not in raw_tags.ids] == keep
            and order.currency_id.is_zero(order.amount_untaxed - PLAN['net_after']), 'Other sources or amount changed')
    require(original.move_line_ids.read(['quantity','product_id','owner_id','result_package_id','lot_id']) == old_moves
            and raw.move_line_ids.read(['quantity','product_id','owner_id','result_package_id','lot_id']) == raw_moves,
            'Stock movements changed during billing correction')
    require(advances.read(['amount_untaxed','amount_total','step_fruit_tag_ids','step_fruit_state']) == advance_before,
            'Historical advances changed')
    detail = {'original': original.name, 'converted': raw.name, 'raw_tags': raw_tags.ids, 'kilos': PLAN['kilos']}
require(order.step_fruit_state == 'draft' and not order.invoice_ids, 'The proforma must remain unbilled')
require(all(env[model].sudo().search_count([]) == count for model, count in counts.items()),
        'Unexpected new email, notification or accounting document')
proof = dict(detail, proforma=order.name, net_before=PLAN['net_before'],
             net_after=order.amount_untaxed, rows_after=len(source_rows(order)), user=scoped.uid, company=company.id)
env.cr.commit()
env.invalidate_all()
require(order.currency_id.is_zero(order.amount_untaxed - PLAN['net_after']), 'Committed amount differs')
print('PACKED_FRUIT_TICKET_OK ' + json.dumps(proof, default=str))
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('ticket', type=int, choices=(399, 400))
    parser.add_argument('plan', type=Path)
    parser.add_argument('certificate', type=Path)
    parser.add_argument('evidence', type=Path)
    args = parser.parse_args()
    assert os.geteuid() == 0
    plan = json.loads(args.plan.read_text())
    certificate = json.loads(args.certificate.read_text())
    assert certificate['environment'] == 'cerro' and certificate['business_preserved']
    assert certificate['database'].startswith(f'MANAGEMENT_QA_CERRO_t{args.ticket}_')
    assert certificate['feature'] == 'producer-change'
    version = '18.0.1.4.4' if args.ticket == 399 else '18.0.1.4.5'
    config = Path('/etc/odoo18-cerroelplomo.conf')
    parser_config = configparser.ConfigParser(interpolation=None)
    parser_config.read(config)
    opts = parser_config['options']
    db = 'CERRO_EL_PLOMO'
    assert opts['db_name'] == db and opts['db_user'] == 'cerro_odoo18'
    roots = [Path(root.strip()) for root in opts['addons_path'].split(',')]
    module = 'step_packing_producer_change'
    active = next(root / module for root in roots if (root / module / '__manifest__.py').is_file())
    certified = args.certificate.parent / 'addons' / module
    assert tree_hash(active) == tree_hash(certified), 'Active module differs from certified package'
    native = Path(__file__).with_name('native_business_profile.py').read_text()
    probe = native + '\nPLAN=' + repr(plan) + '\nTICKET=' + repr(args.ticket) + '\nVERSION=' + repr(version) + '\n' + PROBE
    args.evidence.mkdir(parents=True, mode=0o700, exist_ok=False)
    with open('/run/lock/steps-environments.lock', 'a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        for entry in Path('/proc').glob('[0-9]*/cmdline'):
            try:
                argv = entry.read_bytes().decode(errors='replace').split('\0')
            except OSError:
                continue
            if any(Path(arg).name == 'odoo-bin' for arg in argv):
                assert not any(arg in ('-i', '-u', '--init', '--update') or arg.startswith(('--init=', '--update=')) for arg in argv)
        assert subprocess.check_output(['systemctl', 'is-active', 'odoo18-cerroelplomo.service'], text=True).strip() == 'active'
        assert tree_hash(active) == tree_hash(certified)
        stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
        backup = Path('/opt/steps_backups') / f't{args.ticket}_packed_fruit_{stamp}'
        backup.mkdir(mode=0o700)
        with (backup/'source.dump').open('wb') as stream:
            subprocess.run(['sudo', '-u', 'postgres', 'pg_dump', '-Fc', db], stdout=stream, check=True)
        with (backup/'source.dump').open('rb') as stream:
            subprocess.run(['sudo', '-u', 'postgres', 'pg_restore', '-f', '/dev/null'], stdin=stream, check=True)
        (backup/'odoo.conf').write_bytes(config.read_bytes())
        output = odoo(config, db, opts['db_user'], Path('/opt/odoo18/odoo-bin'), args.evidence/'apply.log', probe)
        evidence = (args.evidence/'apply.log').read_text()
        results = [json.loads(line.split('PACKED_FRUIT_TICKET_OK ', 1)[1]) for line in evidence.splitlines()
                   if line.startswith('PACKED_FRUIT_TICKET_OK ')]
        assert len(results) == 1, 'Native operation result not found'
        proof = dict(results[0], backup=str(backup), commit=certificate['commit'], release_sha256=certificate['release_sha256'])
        (args.evidence/'result.json').write_text(json.dumps(proof, indent=2))
        print(json.dumps(proof), flush=True)


if __name__ == '__main__':
    main()
