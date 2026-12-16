"""Certify and publish the existing nursery location form with its area field."""

import argparse
import fcntl
import json
import os
from pathlib import Path
import re

from release_nursery_review import (
    BACKUP_ROOT, DATABASE, MODULE, ODOO, PROTECTED_TABLES, TARGET, assert_idle,
    assert_versions, check, deploy, file_hash, get_user, modules, odoo,
)

CHECKS = {"nursery_location_area"}


def verify(conf, db, user, stage, company_id, *, exercise):
    payload = f"""
from lxml import etree
from odoo.tools import mute_logger
from odoo.tools.safe_eval import safe_eval
from psycopg2.errors import CheckViolation

company = env['res.company'].browse({company_id}).exists()
managers = company.user_ids & env.ref('step_nursery_operations.group_nursery_manager').users
reviewer = managers.filtered(lambda person: person.id > 1 and person.active and not person.share)[:1]
assert reviewer
review = env(user=reviewer.id, su=False, context=dict(env.context, allowed_company_ids=company.ids))
menu = review.ref('step_nursery_operations.menu_nursery_growing_locations')
assert menu.id in review['ir.ui.menu']._visible_menu_ids()
locations = review[menu.action.res_model]
form = etree.fromstring(locations.get_view(view_type='form')['arch'])
assert form.xpath("//field[@name='step_nursery_tray_capacity']/following-sibling::field[@name='step_nursery_area_m2']")
domain = safe_eval(menu.action.domain) + [('company_id', '=', company.id), ('name', '=', 'Invernadero 1')]
location = locations.search(domain)
location.ensure_one()
previous = location.step_nursery_area_m2
if {exercise!r}:
    location.write({{'step_nursery_area_m2': 724.35}})
    location.invalidate_recordset()
    assert location.step_nursery_area_m2 == 724.35
    try:
        with mute_logger('odoo.sql_db'), env.cr.savepoint():
            location.write({{'step_nursery_area_m2': -1}})
            location.flush_recordset()
    except CheckViolation as error:
        assert error.diag.constraint_name == 'stock_location_step_nursery_nonnegative_area'
    else:
        raise AssertionError('La superficie negativa debe rechazarse')
    env.cr.rollback()
    env.invalidate_all(flush=False)
    assert location.step_nursery_area_m2 == previous
env.cr.rollback()
print('NURSERY_LOCATION_AREA_OK')
"""
    name = "area-copy.log" if exercise else "area-live.log"
    assert "NURSERY_LOCATION_AREA_OK" in odoo(conf, db, user, ODOO, stage / name, payload)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("qa", "deploy", "verify"))
    parser.add_argument("commit")
    parser.add_argument("--company-id", type=int, required=True)
    args = parser.parse_args()
    assert os.geteuid() == 0 and re.fullmatch(r"[0-9a-f]{40}", args.commit)
    run_id = "ar" + args.commit[:8]
    root = BACKUP_ROOT.with_name("nursery-location-area")
    root.mkdir(mode=0o711, exist_ok=True)
    stage = root / ("nursery-dev_" + run_id)
    tables = tuple(dict.fromkeys((*PROTECTED_TABLES, "stock_location", "stock_quant")))
    identity = {"company_id": args.company_id, "release_tool": file_hash(Path(__file__))}
    with open("/run/lock/steps-environments.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        assert_idle()
        if args.action == "qa":
            before, _ = assert_versions(DATABASE, Path(__file__).resolve().parents[2], (MODULE,))

            def review(conf, db, user, folder, _port):
                verify(conf, db, user, folder, args.company_id, exercise=True)
                assert modules(DATABASE) == before
                return {"passed": sorted(CHECKS), "source_modules": before, **identity}

            check(run_id, commit=args.commit, upgrade_modules=(MODULE,), review=review,
                  protected_tables=tables, validation_root=root)
        else:
            proof = json.loads((stage / "result.json").read_text())
            assert proof["commit"] == args.commit
            assert all(proof["browser"][key] == val for key, val in identity.items())
            if args.action == "deploy":
                deploy(stage, args.commit, (MODULE,), tables, review_checks=CHECKS, backup_root=root)
            receipt = json.loads((stage / "deployed.json").read_text())
            assert receipt["commit"] == args.commit and modules(DATABASE)[MODULE] == receipt["versions"][MODULE]
            verify(Path(TARGET["config"]), DATABASE, get_user(TARGET["service"]), stage,
                   args.company_id, exercise=False)
            print("NURSERY_LOCATION_AREA_PUBLISHED", json.dumps(receipt), flush=True)


if __name__ == "__main__":
    main()
