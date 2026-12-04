"""Open a disposable read-only review session for a native Cosecha dashboard."""

import argparse
import json
from pathlib import Path
import subprocess

HERE = Path(__file__).resolve().parent
REGISTRY = json.loads((HERE / "environments.json").read_text())["environments"]

SOURCE = """
import json
from pathlib import Path
from odoo import http

proof = Path(PROOF_PATH)
if CLEANUP:
    if proof.is_file():
        state = json.loads(proof.read_text())
        session = http.root.session_store.get(state['session_id'])
        if session.get('db') == env.cr.dbname:
            http.root.session_store.delete(session)
        proof.unlink()
else:
    assert not proof.exists()
    registry = env['step.cosecha.registry']
    reported = (registry.search([('name', '=', 'OC00005-25-nov')], limit=1)
                if env.cr.dbname == 'CERRO_EL_PLOMO' else registry.browse())
    company = reported.company_id
    if env.cr.dbname == 'QA-CERROELPLOMO':
        company = env.ref('base.main_company')
        reported = registry.search([('company_id', '=', company.id), ('state', 'in', ['costo', 'cont'])],
                                   order='date desc, id desc', limit=1)
    business = scoped_business_environment(env, company=company)
    menu = business.ref('step_cosecha.menu_step_cosecha_dashboard')
    assert menu.id in business['ir.ui.menu']._visible_menu_ids()
    company = business.company
    user = business.user
    session = http.root.session_store.new()
    session.update({'db': env.cr.dbname, 'uid': user.id, 'login': user.login,
                    'context': dict(user.with_user(user).context_get(), allowed_company_ids=company.ids),
                    'session_token': user._compute_session_token(session.sid)})
    http.root.session_store.save(session)
    state = {'route': ORIGIN + '/odoo/action-%s?cids=%s' % (menu.action.id, company.id),
             'session_id': session.sid, 'worksheet': reported.name if reported else False}
    with proof.open('x') as output:
        proof.chmod(0o600)
        output.write(json.dumps(state))
    print('HARVEST_REVIEW_STATE ' + json.dumps(state))
env.cr.rollback()
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("open", "close"))
    parser.add_argument("environment", choices=("development", "cerro", "qa-cerro"))
    args = parser.parse_args()
    target = REGISTRY[args.environment]
    user = subprocess.check_output(
        ["systemctl", "show", "--value", "--property=User", target["service"]], text=True,
    ).strip()
    proof = f"/tmp/steps-harvest-cost-review-{args.environment}.json"
    helper = (HERE / "native_business_profile.py").read_text()
    script = helper + f"\nPROOF_PATH={proof!r}\nORIGIN={target['url']!r}\nCLEANUP={args.mode == 'close'!r}\n" + SOURCE
    response = subprocess.run([
        "sudo", "-u", user, "/usr/bin/python3.10", "/opt/odoo18/odoo-bin", "shell",
        "-c", target["config"], "-d", target["database"], "--db-filter=^" + target["database"] + "$",
        "--no-http", "--workers=0", "--max-cron-threads=0", "--log-level=critical",
    ], input=script, text=True, capture_output=True, cwd="/tmp")
    if response.returncode:
        raise RuntimeError("Native review session could not be prepared or removed")
    if args.mode == "open":
        marker = "HARVEST_REVIEW_STATE "
        data, = [line[len(marker):] for line in response.stdout.splitlines() if line.startswith(marker)]
        print(data)


if __name__ == "__main__":
    main()
