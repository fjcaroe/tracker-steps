"""Rehearse, then apply the same native preview for the reported pending calendar."""
import argparse
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import pwd
import subprocess

from move_ecoplantas_to_development import odoo
from manage_management import digest, tree_hash


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('rehearse', 'apply'))
    parser.add_argument('environment', choices=('development', 'cerro'))
    parser.add_argument('release', type=Path)
    parser.add_argument('certificate', type=Path, help='Passed management stage for this exact destination package')
    parser.add_argument('folio')
    parser.add_argument('evidence', type=Path)
    args = parser.parse_args()
    here = Path(__file__).resolve().parent
    target = json.loads((here / 'environments.json').read_text())['environments'][args.environment]
    passed = json.loads((args.certificate / 'qa_passed.json').read_text())
    release_sha = digest(args.release)
    assert passed['release_sha256'] == release_sha and passed['environment'] == args.environment
    assert passed['feature'] == 'weekly-planning' and passed['business_preserved']
    user = subprocess.check_output(['systemctl', 'show', '-p', 'User', '--value', target['service']], text=True).strip()
    identity = pwd.getpwnam(user)
    args.evidence.mkdir(mode=0o750, parents=True, exist_ok=True)
    os.chown(args.evidence, 0, identity.pw_gid)
    case_file = args.evidence / (args.action + '-case.json')
    case_file.touch(mode=0o600, exist_ok=True)
    os.chown(case_file, identity.pw_uid, identity.pw_gid)
    expected = None
    database = passed['database'] if args.action == 'rehearse' else target['database']
    # The full installed paths and private clone filestore come from the target;
    # prepend only the certified modules, leaving all other installed roots intact.
    import configparser
    config = configparser.ConfigParser(interpolation=None)
    config.read(target['config'])
    extra = ['--addons-path=' + str(args.certificate / 'addons') + ',' + config['options']['addons_path']]
    if args.action == 'rehearse':
        extra += ['--data-dir=' + str(args.certificate / 'data')]
    else:
        expected = json.loads((args.evidence / 'rehearse-case.json').read_text())
        assert expected['release_sha256'] == release_sha and not expected['applied']
        release = json.loads((args.certificate / 'addons' / 'release.json').read_text())
        roots = [Path(part.strip()) for part in config['options']['addons_path'].split(',')]
        for module in release['versions']:
            source = next(root / module for root in roots if (root / module / '__manifest__.py').exists())
            assert tree_hash(source) == tree_hash(args.certificate / 'addons' / module), 'Publish the certified package before applying the calendar repair'
    helper = (here / 'weekly_plan_calendar_case.py').read_text(encoding='utf-8')
    if expected:
        assert expected['helper_sha256'] == hashlib.sha256(helper.encode()).hexdigest(), 'Use the same calendar helper rehearsed in the destination copy'
    script = helper + '\ncalendar_case(env, %r, %r, expected=%r, apply=%r)\n' % (
        args.folio, str(case_file), expected, args.action == 'apply')
    with open('/run/lock/steps-environments.lock', 'a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if args.action == 'apply':
            backup = args.evidence / ('backup-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ') + '.dump')
            with backup.open('wb') as stream:
                subprocess.run(['sudo', '-u', 'postgres', 'pg_dump', '-Fc', database], stdout=stream, check=True)
            subprocess.run(['pg_restore', '--file=/dev/null', str(backup)], check=True)
        result = odoo(target['config'], database, user, Path('/opt/odoo18/odoo-bin'),
                      args.evidence / (args.action + '.log'), script, args=extra)
        proof = json.loads(case_file.read_text())
        proof.update(release_sha256=release_sha, commit=passed['commit'], helper_sha256=hashlib.sha256(helper.encode()).hexdigest())
        case_file.write_text(json.dumps(proof, indent=2))
    print('WEEKLY_CALENDAR_REPAIR_OK ' + json.dumps({'environment': args.environment, 'action': args.action,
        'preserved_tasks': proof['preserved_tasks'], 'created_tasks': proof['created_tasks'],
        'cancelled_tasks': proof['cancelled_tasks'], 'proof': str(case_file)}))


if __name__ == '__main__':
    main()
