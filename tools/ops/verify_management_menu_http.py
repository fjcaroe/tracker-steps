"""Exercise the native T383 menu, actions, and views over an authenticated web session."""
import json
import os
from pathlib import Path
import pwd
import signal
import subprocess
import time
import urllib.error
import urllib.request

from move_ecoplantas_to_development import odoo
import test_nursery_development as qa


GROUPS = ('step_management_costs.menu_management_budget', 'step_management_costs.menu_management_masters',
          'step_management_costs.menu_management_configuration', 'step_management_menu.budget_templates',
          'step_management_menu.budgets', 'step_management_menu.budget_reports',
          'step_management_menu.configuration_general', 'step_management_menu.configuration_budget',
          'step_management_menu.configuration_estimation')
ACTIONS = ('step_management_costs.menu_budget_template', 'step_budget_design.template_import_menu',
           'step_management_costs.menu_operational_budget', 'step_budget_design.machinery_menu',
           'step_budget_design.data_menu', 'step_budget_design.activity_catalog_menu',
           'step_management_menu.agricultural_labor', 'step_management_costs_agriculture.menu_config_season',
           'step_budget_design.actual_costs_plans_menu', 'step_inventory_fruit_tag.menu_fruit_quality')


def exercise(conf, db, user, stage, origin, port=None):
    secret = stage / 'management-menu-session.json'
    account = pwd.getpwnam(user)
    with secret.open('x'):
        secret.chmod(0o600)
    os.chown(secret, account.pw_uid, account.pw_gid)
    prepare = f"""
import json
from pathlib import Path
from odoo import http
file = Path({str(secret)!r})
groups = [env.ref(xmlid) for xmlid in {GROUPS!r}]
menus = [env.ref(xmlid) for xmlid in {ACTIONS!r}]
expected = {{str(group.id): group.child_id.sorted('sequence').ids for group in groups}}
required = set(expected) | {{str(item) for children in expected.values() for item in children}}
users = env['res.users'].search([('active','=',True),('share','=',False),('id','!=',1)], order='id')
for reviewer in users:
    visible = {{str(item) for item in env['ir.ui.menu'].with_user(reviewer)._visible_menu_ids()}}
    if required <= visible and reviewer.has_group('base.group_system'):
        break
else:
    raise AssertionError('No existing reviewer can see all authorized T383 menus')
current = http.root.session_store.new()
current.update({{'db': env.cr.dbname, 'uid': reviewer.id, 'login': reviewer.login,
                'context': dict(reviewer.with_user(reviewer).context_get(), allowed_company_ids=[reviewer.company_id.id]),
                'session_token': reviewer._compute_session_token(current.sid)}})
file.write_text(json.dumps({{'session_id': current.sid, 'company_id': reviewer.company_id.id, 'expected': expected,
                             'user_id': reviewer.id, 'actions': {{str(menu.id): menu.action.id for menu in menus}}}}))
http.root.session_store.save(current)
env.cr.rollback()
"""
    server = None
    log = None
    try:
        odoo(conf, db, user, qa.ODOO, stage / 'menu-session-create.log', prepare)
        session = json.loads(secret.read_text())
        cookie = f"session_id={session['session_id']}; cids={session['company_id']}"
        if port:
            log = (stage / 'menu-web.log').open('w')
            server = subprocess.Popen(['sudo', '-u', user, '/usr/bin/python3.10', qa.ODOO, '-c', str(conf), '-d', db],
                                      stdout=log, stderr=subprocess.STDOUT, cwd='/tmp', start_new_session=True)

        def request(route, params=None):
            headers = {'Cookie': cookie, 'Accept': 'application/json'}
            body = None
            if params is not None:
                headers['Content-Type'] = 'application/json'
                body = json.dumps({'jsonrpc': '2.0', 'method': 'call', 'params': params, 'id': 1}).encode()
            req = urllib.request.Request(origin + route, body, headers)
            with urllib.request.urlopen(req, timeout=120) as response:
                result = json.load(response)
            assert 'error' not in result, result.get('error', {}).get('message')
            return result.get('result', result)

        for attempt in range(90):
            try:
                info = request('/web/session/get_session_info', {})
                break
            except (OSError, ValueError):
                if server is not None:
                    assert server.poll() is None, 'Private webserver exited'
                if attempt == 89:
                    raise
                time.sleep(2)
        assert info['db'] == db and info['uid'] == session['user_id']
        context = info['user_context']
        context['allowed_company_ids'] = [session['company_id']]
        menu_tree = request('/web/webclient/load_menus/t383')
        for menu_id, children in session['expected'].items():
            assert menu_tree[menu_id]['children'] == children, (menu_id, menu_tree[menu_id]['children'], children)
        checked = []
        for menu_id, action_id in session['actions'].items():
            action = request('/web/action/load', {'action_id': action_id, 'additional_context': context})
            assert action['id'] == action_id
            if action['type'] == 'ir.actions.server':
                action = request('/web/action/run', {'action_id': action_id, 'context': context})
            assert action['type'] == 'ir.actions.act_window'
            model = action['res_model']
            views = action['views']
            result = request(f'/web/dataset/call_kw/{model}/get_views', {
                'model': model, 'method': 'get_views', 'args': [],
                'kwargs': {'views': views, 'options': {'action_id': action_id}, 'context': context}})
            assert result['views'] and all(view.get('arch') for view in result['views'].values())
            if model == 'product.template':
                form = result['views']['form']['arch']
                assert 'is_labor' in form
                from ast import literal_eval
                domain = literal_eval(action['domain'])
                assert ('type', '=', 'service') in domain and ('is_labor', '=', True) in domain
                data = request('/web/dataset/call_kw/product.template/search_read', {
                    'model': model, 'method': 'search_read', 'args': [domain],
                    'kwargs': {'fields': ['type', 'is_labor'], 'limit': 100, 'context': context}})
                assert all(row['type'] == 'service' and row['is_labor'] for row in data)
            checked.append(model)
        proof = {'target': db, 'menu_groups': len(session['expected']), 'actions': len(checked),
                 'models': checked, 'passed': True}
        (stage / 'menu-http-proof.json').write_text(json.dumps(proof))
        return proof
    finally:
        if server is not None and server.poll() is None:
            os.killpg(server.pid, signal.SIGTERM)
            try:
                server.wait(timeout=15)
            except subprocess.TimeoutExpired:
                os.killpg(server.pid, signal.SIGKILL)
                server.wait(timeout=10)
        if log is not None:
            log.close()
        revoke = f"""
import json
from pathlib import Path
from odoo import http
file = Path({str(secret)!r})
if file.stat().st_size:
    current = http.root.session_store.get(json.loads(file.read_text())['session_id'])
    if current.get('db') == env.cr.dbname:
        http.root.session_store.delete(current)
env.cr.rollback()
"""
        try:
            odoo(conf, db, user, qa.ODOO, stage / 'menu-session-revoke.log', revoke)
        finally:
            secret.unlink(missing_ok=True)
