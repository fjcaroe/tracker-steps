"""T380: certify a bounded Odoo connection pool and publish only to Steps.

Run on odoo-new as root. QA restores fresh, private databases from Desarrollo
and Steps. The live change is limited to db_maxconn and a service restart.
"""

import argparse
import configparser
import fcntl
import hashlib
import json
import os
from pathlib import Path
import pwd
import re
import shutil
import subprocess
import time
from datetime import datetime, timezone


POOL = 24
BURST = 18
STEPS = ('karo_consultorias', Path('/etc/odoo18.conf'), 'odoo18.service',
         '/opt/odoo18/venv/bin/python')
DEVELOPMENT = ('LAB_TAREAS', Path('/etc/dev_odoo18.conf'), 'odoo18-dev.service',
               '/usr/bin/python3.10')
ODOO = '/opt/odoo18/odoo-bin'
LOCK = '/run/lock/steps-environments.lock'


def run(*args, **kwargs):
    return subprocess.run(args, check=True, **kwargs)


def output(*args):
    return subprocess.check_output(args, text=True).strip()


def sql(statement, db='postgres'):
    return output('sudo', '-u', 'postgres', 'psql', '-XAt', '-v', 'ON_ERROR_STOP=1',
                  '-d', db, '-c', statement)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def config(path):
    cfg = configparser.ConfigParser(interpolation=None)
    assert cfg.read(path)
    return cfg


def assert_target(target):
    db, path, service, _ = target
    cfg = config(path)['options']
    assert cfg['db_name'] == db
    assert output('systemctl', 'is-active', service) == 'active'
    assert cfg.getint('workers', 0) == 0, 'This release assumes a single threaded Odoo process'


def capacity():
    max_conn = int(sql('SHOW max_connections'))
    reserved = int(sql('SHOW superuser_reserved_connections'))
    current = int(sql("SELECT count(*) FROM pg_stat_activity WHERE backend_type='client backend'"))
    assert max_conn - reserved - current >= POOL + 10, 'Insufficient PostgreSQL headroom'
    return {'max': max_conn, 'reserved': reserved, 'current': current}


def assert_idle():
    for entry in Path('/proc').glob('[0-9]*/cmdline'):
        try:
            args = entry.read_bytes().decode(errors='replace').split('\0')
        except OSError:
            continue
        if any(Path(arg).name == 'odoo-bin' for arg in args):
            assert not any(arg in ('-u', '-i', '--update', '--init') or
                           arg.startswith(('--update=', '--init=')) for arg in args), 'Concurrent Odoo upgrade'


def backup(db, target):
    with target.open('xb') as stream:
        target.chmod(0o600)
        run('sudo', '-u', 'postgres', 'pg_dump', '-Fc', db, stdout=stream)
    with target.open('rb') as stream:
        run('pg_restore', '--file=/dev/null', stdin=stream)


PROBE = r'''
import concurrent.futures
import json
from odoo import api, http, release
from odoo.tools import config
from psycopg2.pool import PoolError

assert config['db_maxconn'] == EXPECTED_POOL
crm_module = env['ir.module.module'].search([('name', '=', 'crm')])
is_crm = crm_module.state == 'installed'
assert is_crm or (env.cr.dbname == 'T380_POOL_DEVELOPMENT' and MODE == 'certify')
model_name = 'crm.lead' if is_crm else 'res.partner'
group = env.ref('sales_team.group_sale_salesman' if is_crm else 'base.group_user')
users = env['res.users'].search([('active', '=', True), ('share', '=', False), ('groups_id', 'in', group.id)])
assert users
actor = users.filtered(lambda u: u.partner_id.id == 3)[:1] or users[:1]
context = dict(actor.with_user(actor).context_get(), allowed_company_ids=[actor.company_id.id])
leads = env[model_name].with_user(actor).with_context(context)
menu = leads.env.ref('crm.menu_crm_opportunities' if is_crm else 'contacts.res_partner_menu_contacts')
assert menu.id in leads.env['ir.ui.menu']._visible_menu_ids()
menu_action = menu.action.with_user(actor).with_context(context)
action = menu_action.run() if is_crm else menu_action.read()[0]
assert action['res_model'] == model_name
form = leads.get_view(view_type='form')
assert form['arch'] and ('stage_id' if is_crm else 'name') in form['arch']
fields = {name: {} for name in (('id', 'name', 'stage_id', 'partner_id') if is_crm else ('id', 'name'))}
sample = leads.search([], limit=1)
if sample:
    assert sample.web_read(fields)[0]['id'] == sample.id

proof = {'database': env.cr.dbname, 'odoo': release.version, 'model': model_name,
         'crm': crm_module.latest_version,
         'uid': actor.id, 'menu': menu.id, 'action': action['id'], 'form': form['id'],
         'sample_read': bool(sample), 'pool': EXPECTED_POOL}
if MODE == 'baseline':
    cursors = []
    try:
        for index in range(BURST):
            cursors.append(env.registry.cursor())
    except PoolError:
        proof['exhausted_after'] = len(cursors)
    finally:
        for cursor in cursors:
            cursor.close()
    assert 'exhausted_after' in proof
elif MODE == 'certify':
    cursors = []
    try:
        for index in range(BURST):
            cursors.append(env.registry.cursor())
        def read(cursor):
            model = api.Environment(cursor, actor.id, context)[model_name]
            result = model.web_search_read([], fields, limit=1)
            return isinstance(result['records'], list)
        with concurrent.futures.ThreadPoolExecutor(max_workers=BURST) as executor:
            assert all(executor.map(read, cursors))
        proof['simultaneous_reads'] = BURST
    finally:
        for cursor in cursors:
            cursor.close()
elif MODE == 'live':
    import urllib.request
    session = http.root.session_store.new()
    session.update({'db': env.cr.dbname, 'uid': actor.id, 'login': actor.login,
                    'context': context, 'session_token': actor._compute_session_token(session.sid)})
    http.root.session_store.save(session)
    def rpc(route, params):
        request = urllib.request.Request('https://stepsapp.cl' + route,
            data=json.dumps({'jsonrpc': '2.0', 'method': 'call', 'params': params, 'id': 1}).encode(),
            headers={'Content-Type': 'application/json', 'Cookie': 'session_id=' + session.sid})
        with urllib.request.urlopen(request, timeout=30) as response:
            result = json.load(response)
        assert 'error' not in result, 'CRM web RPC failed: ' + route
        return result['result']
    def dataset(method, args, kwargs):
        return rpc('/web/dataset/call_kw/crm.lead/' + method,
                   {'model': 'crm.lead', 'method': method, 'args': args,
                    'kwargs': dict(kwargs, context=context)})
    try:
        loaded = rpc('/web/action/load', {'action_id': action['id']})
        assert loaded['res_model'] == 'crm.lead'
        views = dataset('get_views', [[(False, 'kanban'), (False, 'form')]], {})
        assert 'stage_id' in views['views']['form']['arch']
        if sample:
            assert dataset('web_read', [sample.ids], {'specification': fields})[0]['id'] == sample.id
        def read(_):
            return isinstance(dataset('web_search_read', [], {'domain': [], 'specification': fields,
                                                              'limit': 1})['records'], list)
        with concurrent.futures.ThreadPoolExecutor(max_workers=BURST) as executor:
            assert all(executor.map(read, range(BURST)))
        proof['https_crm_reads'] = BURST
    finally:
        http.root.session_store.delete(session)
env.cr.rollback()
print('T380_PROOF ' + json.dumps(proof))
'''


def probe(target, db, cfg, mode, expected_pool, log):
    _, _, service, interpreter = target
    user = output('systemctl', 'show', '--value', '-p', 'User', service)
    script = f'MODE={mode!r}\nEXPECTED_POOL={expected_pool}\nBURST={BURST}\n' + PROBE
    with log.open('x') as stream:
        log.chmod(0o600)
        result = run('sudo', '-u', user, interpreter, ODOO, 'shell', '-c', str(cfg), '-d', db,
                     '--db-filter=^' + db + '$', '--no-http', '--workers=0', '--max-cron-threads=0',
                     '--logfile=/dev/stderr', input=script, text=True, stdout=subprocess.PIPE,
                     stderr=stream, cwd='/opt/odoo18')
        stream.write(result.stdout)
    return json.loads(next(line.removeprefix('T380_PROOF ') for line in result.stdout.splitlines()
                           if line.startswith('T380_PROOF ')))


def qualify(target, stage, label):
    source_db, source_cfg, service, _ = target
    assert_target(target)
    cfg = config(source_cfg)
    options = cfg['options']
    owner = options['db_user']
    assert re.fullmatch(r'[a-z_0-9]+', owner)
    user = output('systemctl', 'show', '--value', '-p', 'User', service)
    account = pwd.getpwnam(user)
    copy_db = f'T380_POOL_{label.upper()}'
    assert not sql(f"SELECT 1 FROM pg_database WHERE datname='{copy_db}'")
    folder = stage / label
    folder.mkdir(mode=0o700)
    folder.chmod(0o750)
    os.chown(folder, 0, account.pw_gid)
    dump = folder / 'source.dump'
    source_hash = sha(source_cfg)
    backup(source_db, dump)
    run('sudo', '-u', 'postgres', 'createdb', '-O', owner, copy_db)
    try:
        with dump.open('rb') as stream:
            run('sudo', '-u', 'postgres', 'pg_restore', '--exit-on-error', '--no-owner',
                '--role=' + owner, '-d', copy_db, stdin=stream)
        # No HTTP, scheduled jobs or outbound mail are enabled in the copy.
        # The probe opens and reads CRM; it never writes operational records.
        data = folder / 'data'
        store = Path(options['data_dir']) / 'filestore' / source_db
        if store.exists():
            shutil.copytree(store, data / 'filestore' / copy_db)
        else:
            data.mkdir()
        run('chown', '-R', f'{account.pw_uid}:{account.pw_gid}', str(data))
        options.update({'db_name': copy_db, 'data_dir': str(data),
                        'max_cron_threads': '0', 'workers': '0', 'db_maxconn': '10'})
        private_cfg = folder / 'odoo.conf'
        def write_config():
            with private_cfg.open('w') as stream:
                cfg.write(stream)
            os.chown(private_cfg, 0, account.pw_gid)
            private_cfg.chmod(0o640)
        result = {'source_config': source_hash, 'dump_sha256': sha(dump)}
        if label == 'steps':
            write_config()
            result['baseline'] = probe(target, copy_db, private_cfg, 'baseline', 10, folder / 'baseline.log')
        options['db_maxconn'] = str(POOL)
        write_config()
        result['candidate'] = probe(target, copy_db, private_cfg, 'certify', POOL, folder / 'candidate.log')
        assert sha(source_cfg) == source_hash, 'Configuration changed during QA'
        return result
    finally:
        run('sudo', '-u', 'postgres', 'dropdb', '--if-exists', copy_db)
        # Retain the protected SQL backup and proof; remove the private file-store copy.
        if (folder / 'data').exists():
            shutil.rmtree(folder / 'data')
        if (folder / 'odoo.conf').exists():
            (folder / 'odoo.conf').unlink()


def publish(stage, proof):
    assert_target(STEPS)
    db, path, service, _ = STEPS
    assert proof['script_sha256'] == sha(Path(__file__)) and proof['pool'] == POOL
    assert all(proof[name]['candidate']['simultaneous_reads'] == BURST for name in ('development', 'steps'))
    assert proof['steps']['candidate']['model'] == 'crm.lead'
    assert proof['steps']['source_config'] == sha(path)
    original = path.read_bytes()
    updated, count = re.subn(rb'(?m)^db_maxconn\s*=\s*10[ \t]*$', b'db_maxconn = 24', original)
    assert count == 1 and updated != original
    availability = capacity()
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    publication = stage / f'publish-{stamp}'
    publication.mkdir(mode=0o700)
    previous = publication / 'odoo.conf.before'
    previous.write_bytes(original)
    previous.chmod(0o600)
    backup(db, publication / 'pre-publish.dump')
    assert path.read_bytes() == original
    try:
        path.write_bytes(updated)
        run('systemctl', 'restart', service)
        for _ in range(30):
            if subprocess.run(['systemctl', 'is-active', '--quiet', service]).returncode == 0:
                break
            time.sleep(1)
        # Give the HTTP listener and registry a moment to initialize before the web probe.
        time.sleep(5)
        live = probe(STEPS, db, path, 'live', POOL, publication / 'live.log')
        assert live['crm'] == proof['steps']['candidate']['crm']
        report = {'capacity': availability, 'config_before': hashlib.sha256(original).hexdigest(),
                  'config_after': sha(path), 'live': live, 'backup': str(publication / 'pre-publish.dump')}
        (publication / 'result.json').write_text(json.dumps(report, indent=2))
        print(json.dumps(report), flush=True)
    except BaseException:
        if path.read_bytes() == updated:
            path.write_bytes(original)
            run('systemctl', 'restart', service)
        raise


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('action', choices=('qa', 'publish'))
    cli.add_argument('commit')
    args = cli.parse_args()
    assert os.geteuid() == 0 and re.fullmatch('[0-9a-f]{40}', args.commit)
    stage = Path('/opt/steps-validation') / ('t380-pool-' + args.commit[:12])
    with open(LOCK, 'a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        assert_idle()
        capacity()
        if args.action == 'qa':
            stage.mkdir(mode=0o750)
            os.chown(stage, 0, pwd.getpwnam('odoo').pw_gid)
            identity = {'commit': args.commit, 'script_sha256': sha(Path(__file__)), 'pool': POOL}
            for label, target in (('development', DEVELOPMENT), ('steps', STEPS)):
                identity[label] = qualify(target, stage, label)
                print(label, json.dumps(identity[label]['candidate']), flush=True)
            (stage / 'result.json').write_text(json.dumps(identity, indent=2))
        else:
            proof = json.loads((stage / 'result.json').read_text())
            assert proof['commit'] == args.commit
            publish(stage, proof)


if __name__ == '__main__':
    main()
