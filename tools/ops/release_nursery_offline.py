"""Certify and publish the nursery work-order app in Desarrollo."""

import argparse
import fcntl
import json
import os
from pathlib import Path
import re
from time import sleep
from urllib.error import URLError
from urllib.request import urlopen

from release_nursery_review import (
    BACKUP_ROOT, DATABASE, HERE, MODULE, ODOO, PORTAL, PROTECTED_TABLES, TARGET,
    assert_idle, assert_versions, check, deploy, file_hash, get_user, modules, odoo,
)


TABLES = PROTECTED_TABLES + ("step_nursery_event", "mrp_workcenter_productivity", "stock_move")
CHECKS = {"nursery_mobile_menu", "native_workorder_form", "offline_native_sync"}
ROOT = BACKUP_ROOT.with_name("nursery-offline")


def inspect(config, database, user, stage, company_id, *, live):
    source = f"""
from lxml import etree

company = env['res.company'].browse({company_id}).exists()
group = env.ref('{MODULE}.group_nursery_operator')
reviewer = (company.user_ids & group.users).filtered(lambda u: u.active and not u.share)[:1]
assert reviewer, 'A nursery operator is required'
review = env(user=reviewer.id, su=False, context=dict(env.context, allowed_company_ids=company.ids))
menu = review.ref('{MODULE}.menu_nursery_offline')
assert not menu.parent_id and menu.id in review['ir.ui.menu']._visible_menu_ids()
assert menu.action.url == '/nursery-offline/'
orders = review['mrp.production'].search([('company_id', '=', company.id),
    ('step_is_nursery_manufacturing', '=', True), ('state', 'not in', ('draft', 'done', 'cancel'))])
workorder = orders.workorder_ids.filtered(lambda wo: wo.state not in ('done', 'cancel'))[:1]
assert workorder, 'An open nursery work order is required'
data = workorder._step_offline_data()
assert data['id'] == workorder.id and data['name'].startswith(workorder.step_nursery_reference)
form = etree.fromstring(workorder.get_view(
    view_id=review.ref('mrp.mrp_production_workorder_form_view_inherit').id, view_type='form')['arch'])
assert form.xpath("//page[@name='time_tracking']//field[@name='step_nursery_shift_number']")
assert form.xpath("//page[@name='nursery_stage_output']//field[@name='step_nursery_stage_output_ids']")
assert form.xpath("//page[@name='components']//field[@name='move_raw_ids']")
assert 'employee_id' in review['mrp.workcenter.productivity']._fields
print('NURSERY_OFFLINE_ACTIVE', workorder.step_nursery_reference)
env.cr.rollback()
"""
    log = stage / ("offline-live.log" if live else "offline-copy.log")
    assert "NURSERY_OFFLINE_ACTIVE" in odoo(config, database, user, ODOO, log, source)
    if live:
        for path, markers in {
            "/nursery-offline/": ('id="workorder"', 'id="workorder_time"', 'manifest.webmanifest'),
            "/nursery-offline/sw.js": ('steps-nursery-shell-v4', 'icon-512.png'),
            "/nursery-offline/assets/manifest.webmanifest": ('"standalone"', '"/nursery-offline/"'),
            "/nursery-offline/assets/app.js": ('workorder_time', 'workorder_component'),
        }.items():
            for attempt in range(3):
                try:
                    with urlopen(PORTAL + path, timeout=35) as response:
                        assert response.status == 200
                        payload = response.read().decode()
                        assert all(marker in payload for marker in markers), path
                    break
                except (TimeoutError, URLError):
                    if attempt == 2:
                        raise
                    sleep(3)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("qa", "deploy", "verify"))
    parser.add_argument("commit")
    parser.add_argument("--company-id", type=int, required=True)
    args = parser.parse_args()
    assert os.geteuid() == 0 and re.fullmatch(r"[a-f0-9]{40}", args.commit)
    assert (TARGET["database"], TARGET["role"], TARGET["url"]) == (DATABASE, "qa", PORTAL)
    ROOT.mkdir(mode=0o711, exist_ok=True)
    run_id = "of" + args.commit[:8]
    stage = ROOT / ("nursery-dev_" + run_id)
    identity = {"company_id": args.company_id, "release_tool": file_hash(Path(__file__))}
    names = (MODULE,)

    with open("/run/lock/steps-environments.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        assert_idle()
        if args.action == "qa":
            installed, _ = assert_versions(DATABASE, HERE.parents[1], names)

            def review(config, db, user, work, _port):
                inspect(config, db, user, work, args.company_id, live=False)
                assert modules(DATABASE) == installed
                return {"passed": sorted(CHECKS), "source_modules": installed, **identity}

            check(run_id, commit=args.commit, upgrade_modules=names, review=review,
                  protected_tables=TABLES, validation_root=ROOT)
            return

        proof = json.loads((stage / "result.json").read_text())
        assert proof["commit"] == args.commit and all(proof["browser"][key] == val for key, val in identity.items())
        if args.action == "deploy":
            deploy(stage, args.commit, names, TABLES, review_checks=CHECKS, backup_root=ROOT)
        receipt = json.loads((stage / "deployed.json").read_text())
        assert receipt["commit"] == args.commit and modules(DATABASE)[MODULE] == receipt["versions"][MODULE]
        inspect(Path(TARGET["config"]), DATABASE, get_user(TARGET["service"]), stage, args.company_id, live=True)
        print("NURSERY_OFFLINE_VERIFIED", receipt["versions"], flush=True)


if __name__ == "__main__":
    main()
