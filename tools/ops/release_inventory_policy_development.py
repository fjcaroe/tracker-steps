"""Certify and publish inventory policy and maintenance modules in Desarrollo."""
import argparse
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import pwd
import re
import shutil
import subprocess

from deploy_ecoplantas_pilot import assert_idle
from manage_ecoplantas_greenhouse import TABLES as CORE_TABLES, credentials, deliveries, preserve, snapshot
from move_ecoplantas_to_development import (
    HERE, TARGET, config, dump, file_hash, get_user, modules, odoo, package_hash,
    private_db, put_overlay, query, run, store_copy, write_config,
)
from test_nursery_development import _neutralize, historical_audit, restore_historical_audit

MODULE = 'step_inventory_policy'
MAINTENANCE = 'step_maintenance_costs'
MAINTENANCE_STOCK = 'step_maintenance_stock'
MAINTENANCE_REPORT = 'step_maintenance_report'
COUNT_CATEGORY = 'step_stock_count_category'
PARTNER_PROFILE = 'step_partner_sales_profile'
OPERATIONS = (MAINTENANCE_REPORT, COUNT_CATEGORY)
ODOO = '/opt/odoo18/odoo-bin'
TABLES = CORE_TABLES + ('stock_warehouse_orderpoint', 'stock_valuation_layer', 'mrp_workorder',
    'mrp_bom', 'mrp_bom_line', 'res_company', 'res_users',
    'product_supplierinfo', 'product_pricelist', 'product_pricelist_item')
FLOW = HERE / 'inventory_policy_flow.py'
MAINTENANCE_FLOW = HERE / 'verify_maintenance_costs.py'
MAINTENANCE_STOCK_FLOW = HERE / 'verify_maintenance_stock.py'
OPERATIONS_FLOW = HERE / 'verify_maintenance_report.py'
COUNT_CATEGORY_FLOW = HERE / 'verify_stock_count_category.py'
PARTNER_PROFILE_FLOW = HERE / 'verify_partner_sales_profile.py'


def operations_hash(root):
    hashes = {name: package_hash(root / name) for name in OPERATIONS}
    return hashlib.sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest()
MAINTENANCE_TABLES = CORE_TABLES + (
    'maintenance_request', 'maintenance_equipment', 'hr_contract', 'hr_employee',
    'account_move', 'account_move_line', 'res_company', 'res_users',
)


def verify(conf, db, user, folder, exercise, flow):
    payload = flow.read_text(encoding="utf8")
    if flow == OPERATIONS_FLOW:
        payload += '\n' + COUNT_CATEGORY_FLOW.read_text(encoding="utf8")
    output = odoo(conf, db, user, ODOO, folder / ('flow.log' if exercise else 'live.log'),
        'EXERCISE = ' + repr(exercise) + '\n' + payload)
    if flow == MAINTENANCE_FLOW:
        assert 'MAINTENANCE_COSTS_VERIFIED' in output, output[-5000:]
        return {'exercised': exercise}
    if flow == PARTNER_PROFILE_FLOW:
        assert 'PARTNER_SALES_PROFILE_OK' in output
        return {'exercised': exercise}
    if flow == OPERATIONS_FLOW:
        return {key: json.loads(next(line.removeprefix(marker) for line in output.splitlines()
                                     if line.startswith(marker)))
                for key, marker in (('report', 'MAINTENANCE_REPORT_VERIFIED '),
                                    ('counts', 'STOCK_COUNT_CATEGORY_VERIFIED '))} | {'exercised': exercise}
    marker = 'MAINTENANCE_STOCK_VERIFIED ' if flow == MAINTENANCE_STOCK_FLOW else 'INVENTORY_POLICY_VERIFIED '
    return json.loads(next(line.split(' ', 1)[1] for line in output.splitlines()
                          if line.startswith(marker)))


def install(conf, db, user, folder, module, tables, dependencies):
    before = modules(db)
    names = OPERATIONS if module == MAINTENANCE_REPORT else (module,)
    assert not set(names) & before.keys() and dependencies <= before.keys()
    assert not query(db, "SELECT name FROM ir_module_module WHERE state IN ('to install','to upgrade','to remove')")
    rows, passwords, mail = snapshot(db, tables=tables), credentials(db), deliveries(db)
    memberships = query(db, 'SELECT cid,user_id FROM res_company_users_rel ORDER BY cid,user_id')
    business, audit = historical_audit(db, snapshot(db))
    odoo(conf, db, user, str(HERE / 'run_canonical_fruit_upgrade.py'), folder / 'install.log',
         args=('-i', ','.join(names), '--stop-after-init'))
    assert modules(db) == dict(before, **dict.fromkeys(names, '18.0.1.0.0')), 'Unexpected module change'
    restore_historical_audit(db, business, audit)
    preserve(db, rows, passwords, mail, tables=tables)
    assert query(db, 'SELECT cid,user_id FROM res_company_users_rel ORDER BY cid,user_id') == memberships
    return rows, passwords, mail


def run_release(args, *, module, flow, tables, dependencies, ticket, prefix, slug):
    assert os.geteuid() == 0 and re.fullmatch('[a-f0-9]{40}', args.commit)
    assert (TARGET['database'], TARGET['role'], TARGET['url']) == (
        'LAB_TAREAS', 'qa', 'https://desarrollo.stepsapp.cl')
    status = {
        MODULE: 'INVENTORY_POLICY',
        MAINTENANCE: 'MAINTENANCE_COSTS',
        MAINTENANCE_STOCK: 'MAINTENANCE_STOCK',
        MAINTENANCE_REPORT: 'MAINTENANCE_OPERATIONS',
        PARTNER_PROFILE: 'PARTNER_SALES_PROFILE',
    }[module]
    token = prefix + args.commit[:10]
    stage = Path('/srv/odoo-data/managed-ticket-artifacts') / ticket / token
    db = 'ECOPLANTAS_DEV_QA_' + token
    conf = Path(TARGET['config'])
    user = get_user(TARGET['service'])
    account = pwd.getpwnam(user)
    source = HERE.parents[1]
    names = OPERATIONS if module == MAINTENANCE_REPORT else (module,)
    tools = [Path(__file__).name, flow.name, 'run_canonical_fruit_upgrade.py', 'preserve_fruit_constraints.py']
    if module == MAINTENANCE_REPORT:
        tools.append(COUNT_CATEGORY_FLOW.name)

    def addon_hash(root):
        return operations_hash(root) if module == MAINTENANCE_REPORT else package_hash(root / module)

    identity = {'commit': args.commit, 'package_sha256': addon_hash(source),
                'tools': {name: file_hash(HERE / name) for name in tools}}
    with open('/run/lock/steps-environments.lock', 'a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        assert_idle()
        if args.action == 'qa':
            current = {'modules': modules(TARGET['database']), 'config_sha256': file_hash(conf)}
            assert not set(names) & current['modules'].keys()
            stage.mkdir(mode=0o750, parents=True)
            os.chown(stage, 0, account.pw_gid)
            overlay = stage / 'addons'
            for name in names:
                shutil.copytree(source / name, overlay / name, ignore=shutil.ignore_patterns('__pycache__'))
            assert addon_hash(overlay) == identity['package_sha256']
            cfg = config(conf)
            data = stage / 'data'
            data.mkdir(mode=0o700)
            store_copy(cfg, TARGET['database'], data / 'filestore' / db)
            for path in (data, *data.rglob('*')):
                os.chown(path, account.pw_uid, account.pw_gid)
            cfg['options'].update(db_name=db, dbfilter='^' + db + '$', db_host='127.0.0.1',
                data_dir=str(data), workers='0', max_cron_threads='0', list_db='False',
                http_interface='127.0.0.1')
            put_overlay(cfg, overlay)
            copy_conf = stage / 'copy.conf'
            write_config(cfg, copy_conf)
            os.chown(copy_conf, 0, account.pw_gid)
            copy_conf.chmod(0o640)
            dump(TARGET['database'], stage / 'source.dump')
            with private_db(db, cfg['options']['db_user'], stage):
                run('sudo', '-u', 'postgres', 'createdb', '-O', cfg['options']['db_user'], db)
                try:
                    query(db, 'CREATE EXTENSION IF NOT EXISTS pg_trgm; CREATE EXTENSION IF NOT EXISTS unaccent;')
                    with (stage / 'source.dump').open('rb') as stream:
                        run('sudo', '-u', 'postgres', 'pg_restore', '--no-owner', '--no-acl', '--no-comments',
                            '--role', cfg['options']['db_user'], '-d', db, stdin=stream)
                    query(db, 'UPDATE ir_cron SET active=false; UPDATE ir_mail_server SET active=false;')
                    _neutralize(copy_conf, db, user, stage)
                    rows, passwords, mail = install(copy_conf, db, user, stage, module, tables, dependencies)
                    report = verify(copy_conf, db, user, stage, True, flow)
                    preserve(db, rows, passwords, mail, tables=tables)
                    if module == MODULE:
                        assert not query(db, "SELECT id FROM product_product WHERE default_code='QA-T337'")
                finally:
                    run('sudo', '-u', 'postgres', 'dropdb', '--if-exists', db)
                    copy_conf.unlink()
            assert file_hash(conf) == current['config_sha256'] and modules(TARGET['database']) == current['modules']
            (stage / 'qa.json').write_text(json.dumps(dict(identity, **current, report=report)))
            print(status + '_QA_OK', stage, flush=True)
        else:
            proof = json.loads((stage / 'qa.json').read_text())
            assert all(proof[key] == value for key, value in identity.items())
            assert proof['report']['exercised']
            if module == MODULE:
                assert proof['report']['receipt_done'] and proof['report']['foreign_hidden']
            assert addon_hash(stage / 'addons') == proof['package_sha256']
            if args.action == 'publish':
                assert file_hash(conf) == proof['config_sha256'] and modules(TARGET['database']) == proof['modules']
                release = Path('/opt/steps-managed/releases/development') / (args.commit + '-' + slug)
                assert not release.exists()
                shutil.copytree(stage / 'addons', release, ignore=shutil.ignore_patterns('__pycache__'))
                assert addon_hash(release) == proof['package_sha256']
                backup = stage / datetime.now(timezone.utc).strftime('publish-%Y%m%dT%H%M%SZ')
                backup.mkdir(mode=0o700)
                shutil.copy2(conf, backup / 'development.conf')
                cfg = config(conf)
                run('systemctl', 'stop', TARGET['service'])
                try:
                    dump(TARGET['database'], backup / 'development.dump')
                    with (backup / 'development.dump').open('rb') as stream:
                        restore_args = ('--file=/dev/null',) if module in (MAINTENANCE_STOCK, MAINTENANCE_REPORT, PARTNER_PROFILE) else ('--list',)
                        run('sudo', '-u', 'postgres', 'pg_restore', *restore_args, stdin=stream, stdout=subprocess.DEVNULL)
                    store_copy(cfg, TARGET['database'], backup / 'filestore')
                    put_overlay(cfg, release)
                    write_config(cfg, conf)
                    install(conf, TARGET['database'], user, backup, module, tables, dependencies)
                except Exception:
                    if modules(TARGET['database']) == proof['modules']:
                        conf.write_bytes((backup / 'development.conf').read_bytes())
                    raise
                finally:
                    run('systemctl', 'start', TARGET['service'])
                receipt = dict(identity, backup=str(backup))
                (stage / 'published.json').write_text(json.dumps(receipt))
            run('systemctl', 'is-active', '--quiet', TARGET['service'])
            report = verify(conf, TARGET['database'], user, stage, False, flow)
            print(status + '_PUBLISHED', json.dumps(report), stage, flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('qa', 'publish', 'verify'))
    parser.add_argument('commit')
    feature = parser.add_mutually_exclusive_group()
    feature.add_argument('--maintenance-costs', action='store_true')
    feature.add_argument('--maintenance-stock', action='store_true')
    feature.add_argument('--maintenance-operations', action='store_true')
    feature.add_argument('--partner-sales-profile', action='store_true')
    args = parser.parse_args()
    if args.partner_sales_profile:
        run_release(args, module=PARTNER_PROFILE, flow=PARTNER_PROFILE_FLOW,
                    tables=CORE_TABLES + ('res_partner', 'res_company', 'res_users',
                                          'sale_order', 'sale_order_line', 'purchase_order', 'purchase_order_line'),
                    dependencies={'sale', 'purchase'}, ticket='t342-t343-partner-profile',
                    prefix='ps', slug='partner-sales-profile')
    elif args.maintenance_operations:
        run_release(args, module=MAINTENANCE_REPORT, flow=OPERATIONS_FLOW,
                    tables=MAINTENANCE_TABLES + (
                        'stock_picking_type', 'stock_location', 'stock_valuation_layer',
                        'step_maintenance_labor', 'step_maintenance_expense', 'calendar_event',
                        'mail_activity', 'step_stock_count_plan', 'step_stock_count_assignment',
                    ),
                    dependencies={'maintenance', 'stock_account', MAINTENANCE, MAINTENANCE_STOCK,
                                  'step_stock_count_policy'},
                    ticket='t340-t341-operations', prefix='mo', slug='maintenance-operations')
    elif args.maintenance_stock:
        run_release(args, module=MAINTENANCE_STOCK, flow=MAINTENANCE_STOCK_FLOW,
                    tables=MAINTENANCE_TABLES + (
                        'stock_picking_type', 'stock_location', 'stock_warehouse', 'stock_valuation_layer',
                        'step_maintenance_labor', 'step_maintenance_expense',
                    ),
                    dependencies={'maintenance', 'stock_account', MAINTENANCE},
                    ticket='t339-maintenance', prefix='ms', slug='maintenance-stock')
    elif args.maintenance_costs:
        run_release(args, module=MAINTENANCE, flow=MAINTENANCE_FLOW, tables=MAINTENANCE_TABLES,
                    dependencies={'maintenance', 'hr_contract', 'step_hr', 'account'},
                    ticket='t338-maintenance', prefix='mt', slug='maintenance-costs')
    else:
        run_release(args, module=MODULE, flow=FLOW, tables=TABLES,
                    dependencies={'stock', 'purchase_stock'},
                    ticket='t337-policy', prefix='ip', slug='inventory-policy')


if __name__ == '__main__':
    main()
