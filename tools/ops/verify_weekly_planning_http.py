"""Read the served weekly planning, OP and operational forms using existing profiles."""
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
    parser.add_argument('environment', choices=('development', 'cerro', 'qa-cerro'))
    parser.add_argument('evidence', type=Path)
    parser.add_argument('--plan', help='Existing plan folio to inspect without changing it')
    args = parser.parse_args()
    here = Path(__file__).resolve().parent
    target = json.loads((here / 'environments.json').read_text())['environments'][args.environment]
    assert subprocess.check_output(['systemctl', 'is-active', target['service']], text=True).strip() == 'active'
    user = subprocess.check_output(['systemctl', 'show', '-p', 'User', '--value', target['service']], text=True).strip()
    account = pwd.getpwnam(user)
    stage = args.evidence / ('weekly-http-' + args.environment + '-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ'))
    stage.mkdir(mode=0o750, parents=True)
    os.chown(stage, 0, account.pw_gid)
    secret = stage / 'session.json'
    secret.touch(mode=0o600)
    os.chown(secret, account.pw_uid, account.pw_gid)
    profile = (here / 'native_business_profile.py').read_text()
    prepare = profile + f'''
import json
from pathlib import Path
from odoo import http
requested_plan = {args.plan!r}
if requested_plan:
    existing = env['step.management.plan'].search([('name', '=', requested_plan)])
    assert len(existing) == 1, 'Existing plan must be unique in the destination'
    scoped = scoped_business_environment(env, company=existing.company_id)
else:
    scoped = scoped_business_environment(env)
assert scoped.user.has_group('step_management_costs.group_management_approver')
actions = {{key: scoped.ref(xmlid).id for key, xmlid in (
 ('plan', 'step_management_costs.action_management_plan'),
 ('report', 'step_management_costs.action_management_weekly_task_report'),
 ('op', 'step_management_costs.action_production_order'))}}
menu_ids = scoped['ir.ui.menu'].search([('action', 'in', ['ir.actions.act_window,%s' % value for value in actions.values()])]).ids
assert len(menu_ids) >= 3 and set(menu_ids) <= scoped['ir.ui.menu']._visible_menu_ids()
versions = {{name: scoped['ir.module.module'].search([('name', '=', name)]).latest_version for name in (
 'step_management_costs', 'step_budget_design', 'step_weekly_production_orders')}}
session = http.root.session_store.new()
session.update({{'db': env.cr.dbname, 'uid': scoped.uid, 'login': scoped.user.login,
 'context': dict(scoped.user.context_get(), allowed_company_ids=scoped.company.ids),
 'session_token': scoped.user._compute_session_token(session.sid)}})
Path({str(secret)!r}).write_text(json.dumps({{'id': session.sid, 'uid': scoped.uid,
 'company': scoped.company.id, 'actions': actions, 'menus': menu_ids, 'versions': versions}}))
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
 if session.get('db') == env.cr.dbname: http.root.session_store.delete(session)
env.cr.rollback()
'''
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
        menus = request('/web/webclient/load_menus/weekly-planning')
        assert all(str(value) in menus for value in session['menus'])

        def call(model, method, values, options=None):
            return request('/web/dataset/call_kw/' + model + '/' + method, {
                'model': model, 'method': method, 'args': values,
                'kwargs': dict(options or {}, context=context),
            })

        inspected = {}
        for key, action_id in session['actions'].items():
            action = request('/web/action/load', {'action_id': action_id, 'additional_context': context})
            views = call(action['res_model'], 'get_views', [], {'views': action['views'], 'options': {'action_id': action_id}})
            inspected[key] = list(views['views'])
            if key == 'plan':
                form = ElementTree.fromstring(views['views']['form']['arch'])
                for field in ('production_order_ids', 'amount_clp', 'activity_id', 'product_id'):
                    assert form.find(f".//field[@name='{field}']") is not None, field
            if key == 'report':
                pivot = ElementTree.fromstring(views['views']['pivot']['arch'])
                for field in ('amount_clp', 'amount_usd', 'quantity'):
                    assert pivot.find(f"field[@name='{field}']") is not None, field
            if key == 'op':
                form = ElementTree.fromstring(views['views']['form']['arch'])
                assert form.find(".//field[@name='budget_id']") is not None

        models = ('step.tarja', 'stock.picking', 'account.move', 'step.hrs.machinery',
                  'step.agriculture.application', 'step.agriculture.irrigation')
        for model in models:
            view = call(model, 'get_view', [], {'view_type': 'form'})
            form = ElementTree.fromstring(view['arch'])
            assert form.find(".//field[@name='weekly_op_id']") is not None, model
            field = call(model, 'fields_get', [['weekly_op_id']], {'attributes': ['type', 'relation']})['weekly_op_id']
            assert field['type'] == 'many2one' and field['relation'] == 'step.management.production.order'

        plan = None
        if args.plan:
            rows = call('step.management.plan', 'search_read', [[('name', '=', args.plan)]], {
                'fields': ['name', 'budget_id', 'state', 'line_ids', 'production_order_ids'], 'limit': 2})
            assert len(rows) == 1, 'Existing plan must be visible and unambiguous'
            plan = rows[0]
            lines = call('step.management.plan.line', 'read', [plan['line_ids']], {
                'fields': ['activity_id', 'product_id', 'amount_clp', 'amount_usd', 'calendar_mismatch', 'iso_year', 'iso_week', 'state']})
            assert not any(row['calendar_mismatch'] for row in lines if row['state'] != 'cancelled'), 'Existing plan still needs its confirmed calendar preview'
        proof = {'environment': args.environment, 'versions': session['versions'],
                 'company': session['company'], 'profile': session['uid'], 'actions': inspected,
                 'operational_forms': list(models), 'existing_plan': plan}
        (stage / 'proof.json').write_text(json.dumps(proof, indent=2))
        print('WEEKLY_PLANNING_HTTP_OK ' + json.dumps({'environment': args.environment,
            'versions': session['versions'], 'operational_forms': len(models), 'proof': str(stage / 'proof.json')}))
    finally:
        odoo(target['config'], target['database'], user, binary, stage / 'session-revoke.log', revoke)
        if secret.exists():
            secret.unlink()


if __name__ == '__main__':
    main()
