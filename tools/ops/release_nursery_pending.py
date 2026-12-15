"""Certify and publish T323/T332/T334 together without replacing later nursery work."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import re

from release_nursery_review import (
    BACKUP_ROOT, DATABASE, HERE, MODULE, ODOO, TARGET, assert_idle, assert_versions,
    check, deploy, file_hash, get_user, modules, odoo,
)
from release_nursery_stage_output import CHECKS as OUTPUT_CHECKS, TABLES, verify as verify_output
from review_nursery_operational_panel import CHECKS as PANEL_CHECKS, review as verify_panel
from release_nursery_maquila_menu import verify as verify_maquila

CHECKS = OUTPUT_CHECKS | PANEL_CHECKS | {"maquila_stages", "maquila_components", "maquila_margin"}


def verify(config, database, user, stage, company_id, *, live):
    verify_output(config, database, user, stage, company_id, live=live)
    verify_panel(config, database, user, stage, company_id, live=live)
    verify_maquila(config, database, user, stage, company_id, live=live)
    source = f"""
from lxml import etree
company = env['res.company'].browse({company_id})
users = (company.user_ids & env.ref('step_nursery_operations.group_nursery_operator').users
         & env.ref('mrp.group_mrp_manager').users & env.ref('account.group_account_manager').users)
reviewer = users.filtered(lambda user: user.active and not user.share)[:1]
assert reviewer
env = env(user=reviewer.id, su=False, context=dict(env.context, allowed_company_ids=company.ids))
form = etree.fromstring(env['step.nursery.service.bill'].get_view(view_type='form')['arch'])
for name in ('workorder_id', 'sale_line_id', 'stage_quantity', 'material_ids'):
    assert form.xpath('//field[@name=$name]', name=name), name
mo = etree.fromstring(env['mrp.production'].get_view(view_type='form')['arch'])
for name in ('step_nursery_component_custody_id', 'step_nursery_use_own_seed', 'step_nursery_maquila_sale_id'):
    assert mo.xpath('//field[@name=$name]', name=name), name
sale = etree.fromstring(env['sale.order'].get_view(view_type='form')['arch'])
assert sale.xpath('//page[@name="nursery_maquila_margin"]')
env.cr.rollback()
print('NURSERY_PENDING_VERIFIED')
"""
    result = odoo(config, database, user, ODOO, stage / ("pending-live.log" if live else "pending-copy.log"), source)
    assert "NURSERY_PENDING_VERIFIED" in result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("qa", "deploy", "verify"))
    parser.add_argument("commit")
    parser.add_argument("--company-id", type=int, required=True)
    parser.add_argument("--keep-failed-copy", action="store_true", help="Keep a neutralized failed QA copy for diagnosis")
    args = parser.parse_args()
    assert os.geteuid() == 0 and re.fullmatch(r"[a-f0-9]{40}", args.commit)
    validation = BACKUP_ROOT.with_name("nursery-pending-validation")
    validation.mkdir(mode=0o711, exist_ok=True)
    run_id = "pt" + args.commit[:8]
    stage = validation / ("nursery-dev_" + run_id)
    tables = TABLES + ("step_nursery_service_bill", "step_nursery_custody")
    identity = {"company_id": args.company_id, "release_tool": file_hash(Path(__file__))}
    with open("/run/lock/steps-environments.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        assert_idle()
        if args.action == "qa":
            installed, _ = assert_versions(DATABASE, HERE.parents[1], (MODULE,))

            def review(config, database, user, folder, _port):
                verify(config, database, user, folder, args.company_id, live=False)
                assert modules(DATABASE) == installed
                return {"passed": sorted(CHECKS), "source_modules": installed, **identity}

            check(run_id, commit=args.commit, upgrade_modules=(MODULE,), review=review,
                  protected_tables=tables, validation_root=validation, keep_failed_copy=args.keep_failed_copy)
            proof = json.loads((stage / "result.json").read_text())
            assert proof["test_count"] >= 35
        else:
            proof = json.loads((stage / "result.json").read_text())
            assert proof["commit"] == args.commit and proof["test_count"] >= 35
            assert all(proof["browser"][key] == value for key, value in identity.items())
            if args.action == "deploy":
                BACKUP_ROOT.mkdir(mode=0o700, exist_ok=True)
                deploy(stage, args.commit, (MODULE,), tables, review_checks=CHECKS, backup_root=BACKUP_ROOT)
            receipt = json.loads((stage / "deployed.json").read_text())
            assert receipt["commit"] == args.commit and modules(DATABASE)[MODULE] == receipt["versions"][MODULE]
            verify(Path(TARGET["config"]), DATABASE, get_user(TARGET["service"]), stage, args.company_id, live=True)
            print("NURSERY_PENDING_PUBLISHED", json.dumps(receipt), flush=True)


if __name__ == "__main__":
    main()
