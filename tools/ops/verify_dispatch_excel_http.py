"""Check the published dispatch Excel menu/form over an authorized native web session."""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import pwd
import subprocess
import urllib.request
from xml.etree import ElementTree

from move_ecoplantas_to_development import odoo


HERE = Path(__file__).resolve().parent
ODOO = Path('/opt/odoo18/odoo-bin')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('environment', choices=('development', 'cerro'))
    parser.add_argument('evidence', type=Path)
    args = parser.parse_args()
    config = json.loads((HERE / 'environments.json').read_text())['environments'][args.environment]
    assert os.geteuid() == 0 and subprocess.check_output(['systemctl', 'is-active', config['service']], text=True).strip() == 'active'
    user = subprocess.check_output(['systemctl', 'show', '-p', 'User', '--value', config['service']], text=True).strip()
    account = pwd.getpwnam(user)
    stage = args.evidence / datetime.now(timezone.utc).strftime('http-%Y%m%dT%H%M%SZ')
    stage.mkdir(mode=0o750)
    os.chown(stage, 0, account.pw_gid)
    secret = stage / 'session.json'
    with secret.open('x'):
        secret.chmod(0o600)
    os.chown(secret, account.pw_uid, account.pw_gid)
    prepare = f"""
import sys, json
from pathlib import Path
sys.path.insert(0, {str(HERE)!r})
from native_business_profile import scoped_business_environment
from odoo import http
scoped = scoped_business_environment(env)
menu = scoped.ref('step_packing_interplant.dispatch_excel_menu')
assert menu.id in scoped['ir.ui.menu']._visible_menu_ids()
assert scoped.user.has_group('stock.group_stock_user')
assert env['ir.module.module'].search([('name','=','step_packing_interplant')]).latest_version == '18.0.1.0.11'
session = http.root.session_store.new()
session.update({{'db':env.cr.dbname,'uid':scoped.user.id,'login':scoped.user.login,
 'context':dict(scoped.user.context_get(), allowed_company_ids=scoped.company.ids),
 'session_token': scoped.user._compute_session_token(session.sid)}})
Path({str(secret)!r}).write_text(json.dumps({{'id':session.sid,'uid':scoped.user.id,'company':scoped.company.id,
 'menu':menu.id,'action':menu.action.id}}))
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
    try:
        odoo(config['config'], config['database'], user, ODOO, stage / 'session-create.log', prepare)
        session = json.loads(secret.read_text())
        cookie = f"session_id={session['id']}; cids={session['company']}"

        def request(route, params=None):
            headers = {'Cookie': cookie, 'Accept': 'application/json'}
            payload = None
            if params is not None:
                headers['Content-Type'] = 'application/json'
                payload = json.dumps({'jsonrpc': '2.0', 'method': 'call', 'params': params, 'id': 1}).encode()
            req = urllib.request.Request(config['url'] + route, payload, headers)
            with urllib.request.urlopen(req, timeout=90) as response:
                result = json.load(response)
            assert 'error' not in result, result.get('error', {}).get('message')
            return result.get('result', result)

        session_info = request('/web/session/get_session_info', {})
        assert session_info['uid'] == session['uid'] and session_info['db'] == config['database']
        context = dict(session_info['user_context'], allowed_company_ids=[session['company']])
        menus = request('/web/webclient/load_menus/t384')
        assert str(session['menu']) in menus
        action = request('/web/action/load', {'action_id': session['action'], 'additional_context': context})
        model = 'step.packing.dispatch.excel'
        assert action['res_model'] == model and action['target'] == 'new'

        def call(method, args, kwargs):
            return request(f'/web/dataset/call_kw/{model}/{method}', {'model': model, 'method': method,
                'args': args, 'kwargs': dict(kwargs, context=context)})

        views = call('get_views', [], {'views': action['views'], 'options': {'action_id': action['id']}})
        form = ElementTree.fromstring(views['views']['form']['arch'])
        for field in ('file', 'filename', 'sales_program_id', 'destination_address', 'company_id'):
            assert form.find(f".//field[@name='{field}']") is not None
        for button in ('action_preview', 'action_import'):
            assert form.find(f".//button[@name='{button}']") is not None
        tags_model = 'stock.quant.package'
        tag_views = request(f'/web/dataset/call_kw/{tags_model}/get_views', {
            'model': tags_model, 'method': 'get_views', 'args': [],
            'kwargs': {'views': [[False, 'form']], 'options': {}, 'context': context}})
        tag_form = ElementTree.fromstring(tag_views['views']['form']['arch'])
        season_field = tag_form.find(".//field[@name='step_export_season_id']")
        assert season_field is not None and season_field.get('invisible') not in ('1', 'True')
        defaults = call('default_get', [['company_id', 'preview']], {})
        assert defaults['company_id'] == session['company']
        proof = {'environment': args.environment, 'version': '18.0.1.0.11', 'menu': session['menu'],
                 'action': session['action'], 'form': True, 'tag_season_form': True, 'company_defaults': True}
        (stage / 'http-proof.json').write_text(json.dumps(proof))
        print('DISPATCH_EXCEL_HTTP_OK', json.dumps(proof))
    finally:
        try:
            odoo(config['config'], config['database'], user, ODOO, stage / 'session-revoke.log', revoke)
        finally:
            secret.unlink(missing_ok=True)


if __name__ == '__main__':
    main()
