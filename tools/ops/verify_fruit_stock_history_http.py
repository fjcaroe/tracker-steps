"""Check historical fruit balances and the process importer in a served Odoo session."""
import argparse
import ast
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import pwd
import subprocess
import urllib.request
from xml.etree import ElementTree

from move_ecoplantas_to_development import odoo


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('environment', choices=('development', 'cerro'))
    parser.add_argument('evidence', type=Path)
    parser.add_argument('--company', type=int)
    parser.add_argument('--folio', help='Existing original fruit tag to verify in the native report')
    args = parser.parse_args()
    here = Path(__file__).resolve().parent
    target = json.loads((here / 'environments.json').read_text())['environments'][args.environment]
    assert subprocess.check_output(['systemctl', 'is-active', target['service']], text=True).strip() == 'active'
    user = subprocess.check_output(['systemctl', 'show', '-p', 'User', '--value', target['service']], text=True).strip()
    account = pwd.getpwnam(user)
    stage = args.evidence / ('fruit-stock-http-' + args.environment + '-' +
                             datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ'))
    stage.mkdir(mode=0o750)
    os.chown(stage, 0, account.pw_gid)
    secret = stage / 'session.json'
    secret.touch(mode=0o600)
    os.chown(secret, account.pw_uid, account.pw_gid)
    prepare = (here / 'native_business_profile.py').read_text() + f"""
import json
from pathlib import Path
from odoo import http
company = env['res.company'].browse({args.company!r}) if {bool(args.company)!r} else None
scoped = scoped_business_environment(env, company=company)
module = env['ir.module.module'].search([('name','=','step_packing_ticket_revision')])
assert module.latest_version == '18.0.1.2.21'
history = scoped.ref('step_packing_ticket_revision.fruit_stock_history_menu')
importer = scoped.ref('step_packing_ticket_revision.menu_external_packing_process_import')
assert all(menu.id in scoped['ir.ui.menu']._visible_menu_ids() for menu in (history, importer))
session = http.root.session_store.new()
session.update({{'db':env.cr.dbname,'uid':scoped.uid,'login':scoped.user.login,
    'context':dict(scoped.user.context_get(), allowed_company_ids=scoped.company.ids),
    'session_token':scoped.user._compute_session_token(session.sid)}})
Path({str(secret)!r}).write_text(json.dumps({{'id':session.sid, 'uid':scoped.uid,
    'company':scoped.company.id, 'history_menu':history.id, 'history_action':history.action.id,
    'import_menu':importer.id, 'import_action':importer.action.id}}))
http.root.session_store.save(session)
env.cr.rollback()
"""
    revoke = f"""
from pathlib import Path
from odoo import http
import json
file = Path({str(secret)!r})
if file.stat().st_size:
    session = http.root.session_store.get(json.loads(file.read_text())['id'])
    if session.get('db') == env.cr.dbname:
        http.root.session_store.delete(session)
env.cr.rollback()
"""
    binary = Path('/opt/odoo18/odoo-bin')
    try:
        odoo(target['config'], target['database'], user, binary, stage / 'session-create.log', prepare)
        session = json.loads(secret.read_text())

        def request(route, params=None):
            headers = {'Cookie': f"session_id={session['id']}; cids={session['company']}", 'Accept': 'application/json'}
            data = None
            if params is not None:
                headers['Content-Type'] = 'application/json'
                data = json.dumps({'jsonrpc': '2.0', 'method': 'call', 'params': params, 'id': 1}).encode()
            with urllib.request.urlopen(urllib.request.Request(target['url'] + route, data, headers), timeout=90) as response:
                result = json.load(response)
            assert 'error' not in result, result.get('error', {}).get('message')
            return result.get('result', result)

        info = request('/web/session/get_session_info', {})
        assert info['db'] == target['database'] and info['uid'] == session['uid']
        context = dict(info['user_context'], allowed_company_ids=[session['company']])
        menus = request('/web/webclient/load_menus/fruit-stock-history')
        assert all(str(session[key]) in menus for key in ('history_menu', 'import_menu'))

        def call(model, method, values, options):
            return request('/web/dataset/call_kw/' + model + '/' + method, {
                'model': model, 'method': method, 'args': values, 'kwargs': dict(options, context=context),
            })

        def load(key):
            return request('/web/action/load', {'action_id': session[key], 'additional_context': context})

        history = load('history_action')
        assert history['res_model'] == 'stock.quant.package'
        views = call(history['res_model'], 'get_views', [], {'views': history['views'], 'options': {'action_id': history['id']}})
        list_view = ElementTree.fromstring(views['views']['list']['arch'])
        form = ElementTree.fromstring(views['views']['form']['arch'])
        qty_fields = ['step_stock_original_qty', 'step_stock_processed_qty', 'step_stock_repacked_qty',
                      'step_stock_dispatched_qty', 'step_stock_available_qty']
        columns = [node.get('name') for node in list_view.findall('field')]
        index = columns.index(qty_fields[0])
        assert columns[index:index + len(qty_fields)] == qty_fields
        process_list = form.find(".//field[@name='step_stock_processed_tag_ids']/list")
        assert process_list is not None
        for field in ('step_stock_process_ot_id', 'step_actual_boxes', 'step_actual_kg'):
            assert process_list.find(f"field[@name='{field}']") is not None

        class Company(ast.NodeTransformer):
            def visit_Name(self, node):
                assert node.id == 'allowed_company_ids'
                return ast.copy_location(ast.List(elts=[ast.Constant(session['company'])], ctx=ast.Load()), node)

        domain = ast.literal_eval(Company().visit(ast.parse(history['domain'], mode='eval')))
        fields = qty_fields + ['step_stock_balance_ids', 'step_stock_processed_tag_ids', 'step_stock_report_company_id']
        rows = call(history['res_model'], 'search_read', [domain], {'fields': fields, 'limit': 30})
        divided = call(history['res_model'], 'search_read', [domain + [('step_stock_split_child_ids', '!=', False)]],
                       {'fields': fields, 'limit': 30})
        for row in rows + divided:
            assert row['step_stock_report_company_id'][0] == session['company']
            assert abs(row[qty_fields[0]] - sum(row[key] for key in qty_fields[1:])) < 0.011
        example = None
        if args.folio:
            exact = call(history['res_model'], 'search_read', [domain + [('name', '=', args.folio)]],
                         {'fields': fields, 'limit': 2})
            assert len(exact) == 1
            example = exact[0]
            assert abs(example[qty_fields[0]] - sum(example[key] for key in qty_fields[1:])) < 0.011
        processed = example or next((row for row in divided if row['step_stock_processed_tag_ids']), None)
        if processed and processed['step_stock_processed_tag_ids']:
            inputs = call(history['res_model'], 'read', [processed['step_stock_processed_tag_ids']],
                          {'fields': ['step_stock_process_ot_id', 'step_actual_boxes', 'step_actual_kg']})
            assert all(row['step_stock_process_ot_id'] and row['step_actual_boxes'] > 0 and row['step_actual_kg'] > 0 for row in inputs)

        importer = load('import_action')
        importer_views = call(importer['res_model'], 'get_views', [], {
            'views': importer['views'], 'options': {'action_id': importer['id']},
        })
        import_form = ElementTree.fromstring(importer_views['views']['form']['arch'])
        assert import_form.find(".//field[@name='file']") is not None
        assert import_form.find(".//button[@name='action_import']") is not None
        proof = {'environment': args.environment, 'version': '18.0.1.2.21', 'company': session['company'],
                 'history_menu': session['history_menu'], 'import_menu': session['import_menu'],
                 'native_list_and_forms': True, 'rows': len(rows), 'divisions': len(divided),
                 'processed_division': bool(processed and processed['step_stock_processed_tag_ids']), 'business_writes': False}
        if example:
            proof['example'] = {key: example[key] for key in qty_fields}
        (stage / 'proof.json').write_text(json.dumps(proof))
        print('FRUIT_STOCK_HISTORY_HTTP_OK', json.dumps(proof))
    finally:
        try:
            odoo(target['config'], target['database'], user, binary, stage / 'session-revoke.log', revoke)
        finally:
            secret.unlink(missing_ok=True)


if __name__ == '__main__':
    main()
