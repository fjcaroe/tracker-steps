"""Check native payroll menus, form and source records without business writes."""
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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('environment', choices=('sys', 'development', 'cerro', 'qa-cerro'))
    parser.add_argument('evidence', type=Path)
    args = parser.parse_args()
    target = json.loads(Path(__file__).with_name('environments.json').read_text())['environments'][args.environment]
    assert subprocess.check_output(['systemctl', 'is-active', target['service']], text=True).strip() == 'active'
    user = subprocess.check_output(['systemctl', 'show', '-p', 'User', '--value', target['service']], text=True).strip()
    account = pwd.getpwnam(user)
    session_home = Path('/opt/steps-validation') / ('payroll-refresh-http-' + args.environment)
    session_home.mkdir(mode=0o750, exist_ok=True)
    os.chown(session_home, 0, account.pw_gid)
    stage = session_home / datetime.now(timezone.utc).strftime('http-%Y%m%dT%H%M%SZ')
    stage.mkdir(mode=0o750, parents=True)
    os.chown(stage, 0, account.pw_gid)
    secret = stage / 'session.json'
    secret.touch(mode=0o600)
    os.chown(secret, account.pw_uid, account.pw_gid)
    prepare = f'''
import json
from pathlib import Path
from odoo import http
assert env['ir.module.module'].search([('name','=','step_payroll_attendance_refresh')]).latest_version == '18.0.1.0.0'
users = env['res.users'].search([('active','=',True),('share','=',False),('id','!=',1)]).filtered(
    lambda u:u.has_group('hr_payroll.group_hr_payroll_manager'))
for reviewer in users:
    companies = reviewer.company_ids
    company = env['res.company'].browse(7) if env.cr.dbname == 'SyS' else (
        env['res.company'].search([('vat','=','76943293-0'),('parent_id','=',False)])
        if 'CERRO' in env.cr.dbname else reviewer.company_id)
    if company not in companies:
        continue
    scoped = env(user=reviewer, su=False, context=dict(env.context, allowed_company_ids=company.ids))
    menus = scoped['ir.ui.menu'].browse(list(scoped['ir.ui.menu']._visible_menu_ids()))
    menu = menus.filtered(lambda m:m.action and m.action._name=='ir.actions.act_window' and m.action.res_model=='hr.payslip')[:1]
    slip = scoped['hr.payslip'].search([('company_id','=',company.id)],limit=1)
    if menu:
        break
else:
    raise AssertionError('An existing authorized payroll manager is required')
session = http.root.session_store.new()
session.update({{'db':env.cr.dbname,'uid':reviewer.id,'login':reviewer.login,
 'context':dict(reviewer.context_get(),allowed_company_ids=company.ids),
 'session_token':reviewer._compute_session_token(session.sid)}})
Path({str(secret)!r}).write_text(json.dumps({{'id':session.sid,'uid':reviewer.id,'company':company.id,
 'menu':menu.id,'action':menu.action.id,'slip':slip.id}}))
http.root.session_store.save(session)
env.cr.rollback()
'''
    revoke = f'''
import json
from pathlib import Path
from odoo import http
file = Path({str(secret)!r})
if file.stat().st_size:
    session = http.root.session_store.get(json.loads(file.read_text())['id'])
    if session.get('db') == env.cr.dbname:
        http.root.session_store.delete(session)
env.cr.rollback()
'''
    binary = Path('/opt/odoo18/odoo-bin')
    try:
        odoo(target['config'], target['database'], user, binary, stage / 'session-create.log', prepare)
        session = json.loads(secret.read_text())
        cookie = f"session_id={session['id']}; cids={session['company']}"
        def request(route, params=None):
            headers = {'Cookie': cookie, 'Accept': 'application/json'}
            payload = None
            if params is not None:
                headers['Content-Type'] = 'application/json'
                payload = json.dumps({'jsonrpc':'2.0','method':'call','params':params,'id':1}).encode()
            with urllib.request.urlopen(urllib.request.Request(target['url'] + route, payload, headers), timeout=60) as response:
                result = json.load(response)
            assert 'error' not in result, result.get('error', {}).get('message')
            return result.get('result', result)
        info = request('/web/session/get_session_info', {})
        assert info['uid'] == session['uid'] and info['db'] == target['database']
        menus = request('/web/webclient/load_menus/payroll-refresh')
        assert str(session['menu']) in menus
        context = dict(info['user_context'], allowed_company_ids=[session['company']])
        action = request('/web/action/load', {'action_id':session['action'], 'additional_context':context})
        assert action['res_model'] == 'hr.payslip'
        def call(method, values, options):
            return request('/web/dataset/call_kw/hr.payslip/' + method,
                {'model':'hr.payslip','method':method,'args':values,'kwargs':dict(options,context=context)})
        views = call('get_views', [], {'views':action['views'], 'options':{'action_id':action['id']}})
        form = ElementTree.fromstring(views['views']['form']['arch'])
        assert form.find(".//button[@name='compute_sheet']") is not None
        assert form.find(".//field[@name='worked_days_line_ids']") is not None
        if session['slip']:
            rows = call('read', [[session['slip']]], {'fields':['state','company_id','worked_days_line_ids']})
            assert len(rows) == 1 and rows[0]['company_id'][0] == session['company']
        else:
            defaults = call('default_get', [['company_id','state']], {})
            assert defaults['company_id'] == session['company'] and defaults['state'] == 'draft'
        proof = {'environment':args.environment,'version':'18.0.1.0.0','menu':session['menu'],
                 'action':session['action'],'form':True,'native_payslip_read':bool(session['slip']),
                 'native_draft_defaults':not bool(session['slip']),'business_writes':False}
        (stage / 'proof.json').write_text(json.dumps(proof))
        (args.evidence / ('http-' + args.environment + '-proof.json')).write_text(json.dumps(proof))
        print('PAYROLL_REFRESH_HTTP_OK', json.dumps(proof))
    finally:
        try:
            odoo(target['config'], target['database'], user, binary, stage / 'session-revoke.log', revoke)
        finally:
            secret.unlink(missing_ok=True)


if __name__ == '__main__':
    main()
