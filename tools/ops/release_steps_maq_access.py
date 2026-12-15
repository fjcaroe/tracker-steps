"""Certify the company-selection fix for an already-authorized Steps MAQ account."""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re

from deploy_ecoplantas_pilot import assert_idle
from move_ecoplantas_to_development import HERE, TARGET, file_hash, get_user, modules, odoo, query
from release_ecoplantas_ui import assert_versions, deploy
from release_steps_maq import MODULE, DATABASE, PORTAL, SCOPE
import test_nursery_development as qa

ROOT = Path('/srv/odoo-data/managed-ticket-artifacts/steps-maq-access')
CHECKS = {'existing_account', 'native_menu', 'native_form', 'company_memberships'}


def access_state(database):
    sql = """SELECT json_build_array(
        (SELECT json_agg(t ORDER BY id) FROM (SELECT id,company_id,active,share FROM res_users) t),
        (SELECT json_agg(t ORDER BY cid,user_id) FROM res_company_users_rel t),
        (SELECT json_agg(t ORDER BY gid,uid) FROM res_groups_users_rel t),
        (SELECT json_agg(t ORDER BY id) FROM (SELECT id,step_maq_enabled FROM res_company) t))"""
    return hashlib.sha256(query(database, sql).encode()).hexdigest()


def review(conf, database, user, folder, company_id, live=False):
    source = f"""
import json
company = env['res.company'].browse({company_id}).exists()
assert company and company.step_maq_enabled
group = env.ref('step_maquinaria_movil.group_maq_operator')
reviewers = (company.user_ids & group.users).filtered(lambda user: user.active and not user.share)
reviewer = reviewers.filtered(lambda user: not user.company_id.step_maq_enabled)[:1]
assert reviewer, 'An existing authorized account with a different main company is required'
business = env(user=reviewer.id, su=False, context=dict(env.context, allowed_company_ids=company.ids))
menu = business.ref('step_maquinaria_movil.menu_steps_maq')
assert menu.id in business['ir.ui.menu']._visible_menu_ids() and menu.action.url == '/steps-maq'
form = business['step.hrs.machinery'].get_view(view_type='form')['arch']
assert 'step_maq_workorder_id' in form and 'step_maq_tank_posted' in form
assert company in reviewer.company_ids and len(reviewer.company_ids.filtered('step_maq_enabled')) == 1
print('MAQ_ACCESS_REVIEW ' + json.dumps({{'reviewer_id': reviewer.id, 'main_company_id': reviewer.company_id.id,
    'app_company_id': company.id, 'group_unchanged': True}}))
env.cr.rollback()
"""
    output = odoo(conf, database, user, qa.ODOO, folder / ('access-live.log' if live else 'access-copy.log'), source)
    return json.loads(next(line.split(' ', 1)[1] for line in output.splitlines()
                          if line.startswith('MAQ_ACCESS_REVIEW ')))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('qa', 'deploy', 'verify'))
    parser.add_argument('commit')
    parser.add_argument('--company-id', type=int, required=True)
    args = parser.parse_args()
    assert os.geteuid() == 0 and re.fullmatch('[a-f0-9]{40}', args.commit)
    assert (TARGET['database'], TARGET['role'], TARGET['url']) == (DATABASE, 'qa', PORTAL)
    run_id = 'ma' + args.commit[:8]
    stage = ROOT / ('nursery-dev_' + run_id)
    identity = {'company_id': args.company_id, 'release_tool': file_hash(Path(__file__))}
    with open('/run/lock/steps-environments.lock', 'a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        assert_idle()
        if args.action == 'qa':
            initial, _ = assert_versions(DATABASE, HERE.parents[1], (MODULE,))

            def certify(conf, db, user, folder, _port):
                report = review(conf, db, user, folder, args.company_id)
                assert modules(DATABASE) == initial
                assert access_state(db) == access_state(DATABASE)
                return dict(report, passed=sorted(CHECKS), source_modules=initial,
                            access_sha256=access_state(DATABASE), **identity)

            qa.MODULE = MODULE
            ROOT.mkdir(mode=0o751, exist_ok=True)
            qa.check(run_id, commit=args.commit, upgrade_modules=(MODULE,), review=certify,
                     protected_tables=SCOPE, validation_root=ROOT)
            assert json.loads((stage / 'result.json').read_text())['test_count'] >= 6
        else:
            proof = json.loads((stage / 'result.json').read_text())
            assert proof['commit'] == args.commit and proof['test_count'] >= 6
            assert all(proof['browser'][key] == value for key, value in identity.items())
            assert access_state(DATABASE) == proof['browser']['access_sha256']
            if args.action == 'deploy':
                deploy(stage, args.commit, (MODULE,), SCOPE, review_checks=CHECKS,
                       backup_root=ROOT, minimum_tests=6)
            assert access_state(DATABASE) == proof['browser']['access_sha256']
            receipt = json.loads((stage / 'deployed.json').read_text())
            assert receipt['commit'] == args.commit and modules(DATABASE)[MODULE] == receipt['versions'][MODULE]
            report = review(Path(TARGET['config']), DATABASE, get_user(TARGET['service']), stage,
                            args.company_id, live=True)
            print('STEPS_MAQ_ACCESS_PUBLISHED', json.dumps(report), stage, flush=True)


if __name__ == '__main__':
    main()
