"""Inspect advance selectors or rehearse private request values in a fresh clone.

No records are committed. Live destinations support selector inspection only.
"""
import argparse
import configparser
import json
from pathlib import Path
import re
import subprocess

HERE = Path(__file__).resolve().parent
SOURCE = r'''
import json
from odoo import Command
from odoo.exceptions import UserError

try:
    if not REQUEST:
        print('ADVANCE_SELECTORS ' + json.dumps({
            'companies': env['res.company'].search([]).read(['name']),
            'prices': env['product.pricelist'].search([('step_advance_price', '=', True)]).read(
                ['name', 'step_advance_company_ids', 'currency_id']),
            'species': env['step.especie'].search([]).read(['name']),
        }))
    else:
        assert env.cr.dbname.startswith('MANAGEMENT_QA_'), 'Rehearsal requires a disposable clone'
        company = env['res.company'].browse(REQUEST['company_id']).exists()
        business = scoped_business_environment(env, company=company)
        values = dict(REQUEST)
        for name in ('producer_ids', 'species_ids', 'excluded_product_ids'):
            if name in values:
                values[name] = [Command.set(values[name])]
        wizard = business['step.producer.advance.prepare'].with_context(tz='America/Santiago').create(values)
        def preserved():
            result = {}
            for table in ('stock_move', 'stock_quant', 'stock_valuation_layer', 'account_move', 'account_move_line'):
                env.cr.execute('SELECT md5(coalesce(string_agg(t::text, %s ORDER BY id), %s)) FROM ' + table + ' t', ['', ''])
                result[table] = env.cr.fetchone()[0]
            return result
        before = preserved()
        sources = wizard._source_rows()
        assert sources, 'The reported request has no receipt sources in this copy'
        monthly = business['purchase.order'].search([
            ('company_id', '=', company.id), ('step_fruit_proforma', '=', True),
            ('step_advance_proforma', '=', False), ('step_fruit_state', '!=', 'cancel')])
        original = monthly.read(['name', 'step_fruit_state', 'order_line', 'invoice_ids', 'amount_total', 'step_fruit_tag_ids'])
        acceptance_required = False
        try:
            with env.cr.savepoint():
                business['purchase.order']._advance_check_invoiced_fruit(company, sources)
        except UserError:
            acceptance_required = True
        action = wizard.action_prepare()
        quotes = (business['purchase.order'].browse(action['res_id']) if action.get('res_id')
                  else business['purchase.order'].search(action['domain']))
        assert quotes and all(quotes.mapped('step_advance_proforma'))
        retry = wizard.action_prepare()
        again = (business['purchase.order'].browse(retry['res_id']) if retry.get('res_id')
                 else business['purchase.order'].search(retry['domain']))
        assert again == quotes, 'Retry must return the same advances'
        assert monthly.read(['name', 'step_fruit_state', 'order_line', 'invoice_ids', 'amount_total', 'step_fruit_tag_ids']) == original
        assert preserved() == before, 'The rehearsal changed inventory or existing accounting'
        print('ADVANCE_REQUEST_OK ' + json.dumps({
            'database': env.cr.dbname, 'user_id': business.uid, 'company_id': company.id,
            'source_count': len(sources), 'quantity': sum(quotes.order_line.mapped('product_qty')),
            'proformas': quotes.read(['name', 'step_fruit_state', 'amount_untaxed', 'amount_total', 'step_advance_accept_invoiced_fruit']),
            'acceptance_required': acceptance_required, 'retry_same_documents': True,
            'monthly_preserved': True, 'stock_and_accounting_preserved': True,
        }, default=str))
finally:
    env.cr.rollback()
print('PROBE_ROLLBACK_OK')
'''


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('environment', choices=('development', 'cerro', 'qa-cerro'))
    parser.add_argument('--run-id')
    parser.add_argument('--request', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    assert not args.request or args.run_id, 'Request rehearsal requires a clone run ID'
    target = json.loads((HERE / 'environments.json').read_text())['environments'][args.environment]
    config = configparser.ConfigParser(interpolation=None)
    config.read(target['config'])
    paths = config['options']['addons_path']
    database = target['database']
    data = config['options']['data_dir']
    if args.run_id:
        assert re.fullmatch('[a-z0-9_]{1,24}', args.run_id)
        stage = Path('/opt/steps-validation') / ('management_' + args.environment + '_' + args.run_id)
        database = 'MANAGEMENT_QA_' + args.environment.upper() + '_' + args.run_id
        paths = str(stage / 'addons') + ',' + paths
        data = str(stage / 'data')
    user = subprocess.check_output(['systemctl', 'show', '--value', '--property=User', target['service']], text=True).strip()
    request = json.loads(args.request.read_text()) if args.request else None
    script = (HERE / 'native_business_profile.py').read_text() + '\nREQUEST=' + repr(request) + '\n' + SOURCE
    result = subprocess.run(['sudo', '-u', user, '/usr/bin/python3.10', '/opt/odoo18/odoo-bin', 'shell',
        '-c', target['config'], '-d', database, '--addons-path=' + paths, '--data-dir=' + data,
        '--db-filter=^' + database + '$', '--no-http', '--workers=0', '--max-cron-threads=0', '--log-level=error'],
        input=script, text=True, capture_output=True)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(result.stdout + result.stderr)
    args.output.chmod(0o600)
    assert result.returncode == 0 and 'PROBE_ROLLBACK_OK' in result.stdout, 'Read private probe output: ' + str(args.output)
    print('ADVANCE_PROBE_OK ' + str(args.output))


if __name__ == '__main__':
    main()
