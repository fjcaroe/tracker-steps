"""Create/remove an existing-user session for read-only fruit master UI review."""
import argparse
import json
from pathlib import Path
import subprocess

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('environment', choices=('development', 'cerro', 'qa-cerro'))
parser.add_argument('--cleanup', action='store_true')
args = parser.parse_args()
entry = json.loads(Path(__file__).with_name('environments.json').read_text())['environments'][args.environment]
user = subprocess.check_output(['systemctl', 'show', '--value', '--property=User', entry['service']], text=True).strip()
script = '''
import json
from pathlib import Path
from odoo import http
import odoo.addons.step_packing_fruit_masters as addon
proof = Path(PROOF)
if CLEANUP:
    data = json.loads(proof.read_text())
    session = http.root.session_store.get(data['session_id'])
    assert session.get('db') == env.cr.dbname
    http.root.session_store.delete(session)
    proof.unlink()
else:
    assert not proof.exists()
    release = json.loads((Path(addon.__file__).resolve().parent.parent / 'release.json').read_text())
    assert release['versions'] == {'step_packing_fruit_masters': '18.0.1.0.0'}
    candidates = env['res.users'].search([('active','=',True),('share','=',False),('id','!=',1)], order='id')
    for candidate in candidates:
        if not candidate.has_group('stock.group_stock_manager'):
            continue
        company = candidate.company_id
        business = env(user=candidate, su=False, context=dict(env.context, allowed_company_ids=company.ids))
        try:
            for model in ['step.fruit.color','step.fruit.color.group','step.management.fruit.caliber','step.packing.caliber.group']:
                business[model].check_access('read')
            actions = []
            for kind, name in [('color','step_export_client_revision.packing_color'),
                               ('caliber','step_packing_operations.menu_packing_config_fruit_caliber'),
                               ('group','step_packing_operations.menu_packing_config_caliber_group'),
                               ('color-group','step_packing_fruit_masters.packing_color_groups')]:
                menu = business.ref(name)
                assert menu.action and menu.id in business['ir.ui.menu']._visible_menu_ids()
                record = business[menu.action.res_model].search([], limit=1)
                actions.append({'kind':kind,'action':menu.action.id,'menu':menu.id,
                                'model':menu.action.res_model,'record':record.id})
        except Exception:
            continue
        break
    else:
        raise AssertionError('No existing authorized master reviewer')
    session = http.root.session_store.new()
    session.update({'db':env.cr.dbname,'uid':candidate.id,'login':candidate.login,
        'context':dict(candidate.with_user(candidate).context_get(), allowed_company_ids=company.ids),
        'session_token':candidate._compute_session_token(session.sid)})
    http.root.session_store.save(session)
    proof.write_text(json.dumps({'version':'18.0.1.0.0','backend_commit':release['commit'],
        'session_id':session.sid,'url':URL,'company_id':company.id,'user_id':candidate.id,'actions':actions}))
    proof.chmod(0o600)
env.cr.rollback()
print('FRUIT_MASTER_REVIEW_SESSION_OK')
'''
header = 'PROOF=' + repr('/tmp/t247-browser-' + args.environment + '.json') + '\nCLEANUP=' + repr(args.cleanup) + '\nURL=' + repr(entry['url']) + '\n'
result = subprocess.run(['sudo', '-u', user, '/usr/bin/python3.10', '/opt/odoo18/odoo-bin', 'shell',
    '-c', entry['config'], '-d', entry['database'], '--no-http', '--workers=0', '--max-cron-threads=0', '--log-level=critical'],
    input=header + script, text=True, capture_output=True)
assert result.returncode == 0 and 'FRUIT_MASTER_REVIEW_SESSION_OK' in result.stdout, result.stdout[-2000:] + result.stderr[-2000:]
print('FRUIT_MASTER_SESSION_REMOVED' if args.cleanup else 'FRUIT_MASTER_SESSION_READY')
