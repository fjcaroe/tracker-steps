"""Certify a private native product-company migration on a fresh Desarrollo copy."""
import argparse
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import pwd
import subprocess

from deploy_ecoplantas_pilot import assert_idle
from move_ecoplantas_to_development import (
    TARGET, config, dump, file_hash, get_user, modules, odoo, private_db,
    query, run, store_copy, write_config,
)
from test_nursery_development import _neutralize


SOURCE = r'''
import json
from lxml import etree
from odoo import Command
from odoo.exceptions import UserError

company = env['res.company'].browse(PLAN['company_id']).exists()
assert company and company.name == PLAN['company_name']
ids = [row['template_id'] for row in PLAN['products']]
assert len(ids) == len(set(ids)) and ids
products = env['product.template'].with_context(active_test=False).browse(ids).exists()
assert len(products) == len(ids)
variants = products.with_context(active_test=False).product_variant_ids
env.cr.execute('SELECT id FROM product_template WHERE id=ANY(%s) ORDER BY id FOR UPDATE', [ids])
env.cr.execute('SELECT id FROM product_product WHERE id=ANY(%s) ORDER BY id FOR UPDATE', [variants.ids])
products.invalidate_recordset()
by_id = {product.id: product for product in products}
for row in PLAN['products']:
    product = by_id[row['template_id']]
    assert product.name.strip() == row['name'].strip(), 'Product identity changed'
    assert (product.default_code or False) == (row['code'] or False), 'Product code changed'
    assert sorted(product.with_context(active_test=False).product_variant_ids.ids) == sorted(row['variant_ids'])
    assert product.company_id.id in (row['current_company_id'], company.id), 'Product company changed'

def assert_no_foreign_usage():
    fields = env['ir.model.fields'].search([('relation', 'in', ['product.product', 'product.template']),
        ('ttype', '=', 'many2one'), ('store', '=', True)])
    for field in fields:
        if field.model not in env:
            continue
        model = env[field.model].with_context(active_test=False)
        if model._transient or not model._auto or 'company_id' not in model._fields or field.name not in model._fields:
            continue
        linked = variants.ids if field.relation == 'product.product' else ids
        assert not model.search_count([(field.name, 'in', linked), ('company_id', '!=', False),
                                       ('company_id', '!=', company.id)]), 'Foreign usage: ' + field.model + '/' + field.name

tables = ('res_partner', 'stock_quant', 'stock_move', 'stock_move_line', 'stock_picking', 'stock_lot',
          'stock_valuation_layer', 'account_move', 'account_move_line', 'sale_order', 'sale_order_line',
          'purchase_order', 'purchase_order_line', 'project_project', 'project_task', 'mrp_production',
          'mrp_bom', 'mrp_bom_line', 'product_supplierinfo', 'product_pricelist', 'product_pricelist_item',
          'product_category', 'product_taxes_rel', 'product_supplier_taxes_rel')

def fingerprint():
    env.flush_all()
    result = {}
    for table in tables:
        env.cr.execute('SELECT to_regclass(%s)', [table])
        if not env.cr.fetchone()[0]:
            continue
        if table == 'stock_lot':
            # Native stock.lot.company_id is stored and computed from its
            # product. Preserve lot identity/data while allowing that relation.
            env.cr.execute("SELECT count(*), md5(coalesce(string_agg((CASE WHEN product_id=ANY(%s) THEN to_jsonb(t)-ARRAY['company_id','write_date','write_uid'] ELSE to_jsonb(t) END)::text,'' ORDER BY id),'')) FROM stock_lot t", [variants.ids])
        else:
            env.cr.execute("SELECT count(*), md5(coalesce(string_agg(to_jsonb(t)::text,'' ORDER BY to_jsonb(t)::text),'')) FROM " + table + ' t')
        result[table] = env.cr.fetchone()
    for table, selected, ignored in (
        ('product_template', ids, ['company_id', 'write_date', 'write_uid']),
        ('product_product', variants.ids, ['company_id', 'write_date', 'write_uid']),
    ):
        env.cr.execute("SELECT count(*), md5(coalesce(string_agg((CASE WHEN id=ANY(%s) THEN to_jsonb(t)-%s ELSE to_jsonb(t) END)::text,'' ORDER BY id),'')) FROM " + table + ' t', [selected, ignored])
        result[table] = env.cr.fetchone()
    return result

assert_no_foreign_usage()
before = fingerprint()
env.cr.execute('SELECT id,to_jsonb(t) FROM product_template t WHERE id=ANY(%s)', [ids])
template_before = dict(env.cr.fetchall())
env.cr.execute('SELECT id,to_jsonb(t) FROM product_product t WHERE id=ANY(%s)', [variants.ids])
variant_before = dict(env.cr.fetchall())
pending = products.filtered(lambda product: product.company_id != company)
pending.with_context(tracking_disable=True, mail_notrack=True).write({'company_id': company.id})
env.flush_all()
env.invalidate_all()
assert products.company_id == company
lots = env['stock.lot'].with_context(active_test=False).search([('product_id', 'in', variants.ids)])
assert not lots or lots.company_id == company
after = fingerprint()
if after != before:
    changes = {}
    for table, previous, selected in (('product_template', template_before, ids), ('product_product', variant_before, variants.ids)):
        env.cr.execute('SELECT id,to_jsonb(t) FROM ' + table + ' t WHERE id=ANY(%s)', [selected])
        changed_fields = set()
        for record_id, values in env.cr.fetchall():
            changed_fields.update(key for key, value in values.items() if previous[record_id].get(key) != value)
        changes[table] = sorted(changed_fields)
    raise AssertionError('Unexpected changes: ' + json.dumps({'tables': [name for name in before if before[name] != after[name]], 'fields': changes}))
assert_no_foreign_usage()

other = env['res.company'].browse(PLAN['other_company_id'])
reviewers = env['res.users'].search([('active', '=', True), ('share', '=', False), ('id', '!=', 1),
    ('company_ids', 'in', company.ids)])
reviewer = reviewers.filtered(lambda user: other in user.company_ids and user.has_group('base.group_multi_company'))[:1]
assert reviewer, 'An existing reviewer for both companies is required'
own = env(user=reviewer.id, su=False, context=dict(env.context, allowed_company_ids=company.ids))
foreign = env(user=reviewer.id, su=False, context=dict(env.context, allowed_company_ids=other.ids))
assert own['product.template'].with_context(active_test=False).search_count([('id', 'in', ids)]) == len(ids)
assert foreign['product.template'].with_context(active_test=False).search_count([('id', 'in', ids)]) == 0
assert foreign['product.product'].with_context(active_test=False).search_count([('id', 'in', variants.ids)]) == 0
form = etree.fromstring(own['product.template'].get_view(view_type='form')['arch'])
assert form.xpath('//field[@name="company_id"]')

if EXERCISE:
    class RollbackFlow(Exception):
        pass
    try:
        with env.cr.savepoint():
            partner = env['res.partner'].create({'name': 'QA de alcance de productos'})
            warehouse = env['stock.warehouse'].search([('company_id', '=', company.id)], limit=1)
            foreign_warehouse = env['stock.warehouse'].search([('company_id', '=', other.id)], limit=1)
            assert warehouse and foreign_warehouse
            order = own['sale.order'].create({
                'company_id': company.id, 'partner_id': partner.id, 'warehouse_id': warehouse.id,
                'order_line': [Command.create({'product_id': products[0].product_variant_id.id,
                    'product_uom_qty': 1, 'price_unit': 1})],
            })
            order.order_line._check_company()
            foreign_order = foreign['sale.order'].create({
                'company_id': other.id, 'partner_id': partner.id, 'warehouse_id': foreign_warehouse.id,
                'user_id': reviewer.id,
            })
            try:
                with env.cr.savepoint():
                    foreign['sale.order.line'].create({
                        'order_id': foreign_order.id, 'product_id': products[0].product_variant_id.id,
                        'product_uom_qty': 1, 'price_unit': 1,
                    })
                raise AssertionError('Foreign commercial use was accepted')
            except UserError:
                pass
            raise RollbackFlow()
    except RollbackFlow:
        pass
    assert fingerprint() == before, 'Synthetic flow was not rolled back'

env.cr.commit()
env.invalidate_all()
assert products.company_id == company
print('PRODUCT_COMPANY_SCOPED ' + json.dumps({'count': len(products), 'changed': len(pending),
    'company_id': company.id, 'reviewer_id': reviewer.id, 'sample_id': products[0].id,
    'lot_count': len(lots), 'foreign_hidden': True, 'other_business_unchanged': True, 'exercised': EXERCISE}))
'''


def execute(conf, database, user, stage, plan, exercise):
    output = odoo(conf, database, user, '/opt/odoo18/odoo-bin', stage / ('copy.log' if exercise else 'live.log'),
                  'PLAN = ' + repr(plan) + '\nEXERCISE = ' + repr(exercise) + '\n' + SOURCE)
    return json.loads(next(line.split(' ', 1)[1] for line in output.splitlines() if line.startswith('PRODUCT_COMPANY_SCOPED ')))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('qa', 'apply'))
    parser.add_argument('plan', type=Path)
    parser.add_argument('--keep-failed-copy', action='store_true')
    args = parser.parse_args()
    assert os.geteuid() == 0 and TARGET['database'] == 'LAB_TAREAS' and TARGET['role'] == 'qa'
    plan = json.loads(args.plan.read_text())
    identity = {'plan_sha256': file_hash(args.plan), 'script_sha256': file_hash(Path(__file__))}
    token = 'pc' + hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()[:12]
    stage = Path('/srv/odoo-data/managed-ticket-artifacts/t336-product-scope') / token
    db = 'ECOPLANTAS_DEV_QA_' + token
    conf = Path(TARGET['config'])
    cfg = config(conf)
    user = get_user(TARGET['service'])
    account = pwd.getpwnam(user)
    with open('/run/lock/steps-environments.lock', 'a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        assert_idle()
        current = {'modules': modules(TARGET['database']), 'config_sha256': file_hash(conf)}
        if args.action == 'qa':
            stage.mkdir(mode=0o750, parents=True)
            os.chown(stage, 0, account.pw_gid)
            data = stage / 'data'
            data.mkdir(mode=0o700)
            store_copy(cfg, TARGET['database'], data / 'filestore' / db)
            for path in (data, *data.rglob('*')):
                os.chown(path, account.pw_uid, account.pw_gid)
            cfg['options'].update(db_name=db, dbfilter='^' + db + '$', db_host='127.0.0.1',
                data_dir=str(data), workers='0', max_cron_threads='0', list_db='False', http_interface='127.0.0.1')
            copy_conf = stage / 'copy.conf'
            write_config(cfg, copy_conf)
            os.chown(copy_conf, 0, account.pw_gid)
            copy_conf.chmod(0o640)
            dump(TARGET['database'], stage / 'source.dump')
            with private_db(db, cfg['options']['db_user'], stage):
                run('sudo', '-u', 'postgres', 'createdb', '-O', cfg['options']['db_user'], db)
                passed = False
                try:
                    query(db, 'CREATE EXTENSION IF NOT EXISTS pg_trgm; CREATE EXTENSION IF NOT EXISTS unaccent;')
                    with (stage / 'source.dump').open('rb') as stream:
                        run('sudo', '-u', 'postgres', 'pg_restore', '--no-owner', '--no-acl', '--no-comments',
                            '--role', cfg['options']['db_user'], '-d', db, stdin=stream)
                    query(db, 'UPDATE ir_cron SET active=false; UPDATE ir_mail_server SET active=false;')
                    _neutralize(copy_conf, db, user, stage)
                    report = execute(copy_conf, db, user, stage, plan, True)
                    passed = True
                finally:
                    if passed or not args.keep_failed_copy:
                        run('sudo', '-u', 'postgres', 'dropdb', '--if-exists', db)
                        copy_conf.unlink()
                    else:
                        print('PRODUCT_COMPANY_DIAGNOSTIC_COPY', db, flush=True)
            proof = dict(identity, **current, **report)
            (stage / 'qa.json').write_text(json.dumps(proof))
            (stage / 'qa.json').chmod(0o600)
            print('PRODUCT_COMPANY_QA_OK', report['count'], str(stage), flush=True)
        else:
            proof = json.loads((stage / 'qa.json').read_text())
            assert all(proof[key] == value for key, value in {**identity, **current}.items())
            assert proof['exercised'] and proof['foreign_hidden'] and proof['other_business_unchanged']
            backup = stage / ('live-backup-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ') + '.dump')
            run('systemctl', 'stop', TARGET['service'])
            try:
                dump(TARGET['database'], backup)
                run('sudo', '-u', 'postgres', 'pg_restore', '--list', str(backup), stdout=subprocess.DEVNULL)
                report = execute(conf, TARGET['database'], user, stage, plan, False)
                receipt = dict(identity, **report, backup=str(backup))
                (stage / 'applied.json').write_text(json.dumps(receipt))
                (stage / 'applied.json').chmod(0o600)
            finally:
                run('systemctl', 'start', TARGET['service'])
            run('systemctl', 'is-active', '--quiet', TARGET['service'])
            print('PRODUCT_COMPANY_APPLIED', report['count'], str(stage), flush=True)


if __name__ == '__main__':
    main()
