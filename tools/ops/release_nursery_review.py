"""Certify and publish a nursery company's manufacturing review in Desarrollo."""

import argparse
import fcntl
import json
import os
from pathlib import Path
import re

from deploy_ecoplantas_pilot import assert_idle
from move_ecoplantas_to_development import TARGET, file_hash, get_user, modules, odoo
from release_ecoplantas_ui import BUSINESS_TABLES, DATABASE, PORTAL, assert_versions, deploy
from test_nursery_development import HERE, MODULE, ODOO, check


RELEASE_MODULES = (MODULE, "step_nursery_shared_costs")
PROTECTED_TABLES = BUSINESS_TABLES + ("mrp_workorder", "mrp_routing_workcenter", "account_analytic_account",
                                    "account_analytic_line", "step_nursery_cost_run")
CHECKS = {"manufacturing_menu", "production_form", "workorder_form", "allocation_form"}
MAQUILA_CHECKS = {"maquila_menu", "maquila_custody_form", "maquila_manufacturing_form", "maquila_billing_form"}
BACKUP_ROOT = Path("/srv/odoo-data/managed-ticket-artifacts/nursery-review")


def inspect(config, database, user, stage, company_id, *, live, maquila=False):
    source = f"""
from lxml import etree
from odoo.tools.safe_eval import safe_eval

company = env['res.company'].browse({company_id}).exists()
assert company and company.active
group = env.ref('step_nursery_operations.group_nursery_operator')
reviewers = company.user_ids & group.users
reviewer = reviewers.filtered(lambda user: user.active and not user.share)[:1]
assert reviewer, 'The selected company has no active internal user with the Nursery role'
review = env(user=reviewer.id, su=False, context=dict(env.context, allowed_company_ids=company.ids))
menu = review.ref('step_nursery_operations.menu_nursery_manufacturing')
assert menu.id in review['ir.ui.menu']._visible_menu_ids()
orders = review[menu.action.res_model]
orders.search(safe_eval(menu.action.domain), limit=1).read(['state', 'step_nursery_produced_qty'])
form = etree.fromstring(orders.get_view(view_type='form')['arch'])
assert form.xpath("//sheet/notebook/page[1][@name='step_nursery']")
assert form.xpath("//page[@name='step_nursery_output']")
workorder_form = review['mrp.workorder'].get_view(
    view_id=review.ref('mrp.mrp_production_workorder_form_view_inherit').id, view_type='form')['arch']
assert all(field in workorder_form for field in ('step_nursery_reference', 'step_nursery_expected_days'))
allocation = env['step.nursery.cost.run'].get_view(view_type='form')['arch']
assert 'step.nursery.cost.run' == env.ref('step_nursery_shared_costs.menu_cost_run').action.res_model
assert 'action_confirm' in allocation
if {maquila!r}:
    prefix = 'step_nursery_operations.'
    parent = env.ref(prefix + 'menu_nursery_maquila')
    assert parent.id in review['ir.ui.menu']._visible_menu_ids()
    for suffix, model in (('custody', 'step.nursery.custody'), ('maquila_manufacturing', 'mrp.production'),
                          ('service_bill', 'step.nursery.service.bill')):
        submenu = env.ref(prefix + 'menu_nursery_' + suffix)
        assert submenu.parent_id == parent and submenu.action.res_model == model, suffix
    assert form.xpath("//field[@name='step_nursery_custody_id']"), 'Maquila manufacturing form'
    for model, view, field in (
        ('step.nursery.custody', 'view_nursery_custody_form', 'owner_id'),
        ('step.nursery.service.bill', 'view_nursery_service_bill_form', 'partner_id'),
    ):
        native = env[model].get_view(view_id=env.ref(prefix + view).id, view_type='form')['arch']
        assert etree.fromstring(native).xpath("//field[@name='%s']" % field), view
print('NURSERY_REVIEW_OK')
env.cr.rollback()
"""
    log = stage / ("nursery-live.log" if live else "nursery-copy.log")
    odoo(config, database, user, ODOO, log, source)
    assert "NURSERY_REVIEW_OK" in log.read_text()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("qa", "deploy", "verify"))
    parser.add_argument("commit")
    parser.add_argument("--company-id", type=int, required=True)
    parser.add_argument("--maquila", action="store_true")
    args = parser.parse_args()
    assert os.geteuid() == 0 and re.fullmatch(r"[a-f0-9]{40}", args.commit)
    assert (TARGET["database"], TARGET["role"], TARGET["url"]) == (DATABASE, "qa", PORTAL)
    run_id = "ag" + args.commit[:8]
    stage = Path("/opt/steps-validation/nursery-dev_" + run_id)
    release_tool = file_hash(Path(__file__))
    release_modules = (MODULE,) if args.maquila else RELEASE_MODULES
    checks = CHECKS | MAQUILA_CHECKS if args.maquila else CHECKS
    tables = PROTECTED_TABLES + (("step_nursery_custody", "step_nursery_service_bill") if args.maquila else ())
    with open("/run/lock/steps-environments.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        assert_idle()
        if args.action == "qa":
            installed, _ = assert_versions(DATABASE, HERE.parents[1], release_modules)

            def review(config, database, user, folder, _port):
                inspect(config, database, user, folder, args.company_id, live=False, maquila=args.maquila)
                assert modules(DATABASE) == installed
                return {"passed": sorted(checks), "source_modules": installed, "release_tool": release_tool,
                        "company_id": args.company_id}

            check(run_id, commit=args.commit, upgrade_modules=release_modules, review=review,
                  protected_tables=tables)
        elif args.action == "deploy":
            proof = json.loads((stage / "result.json").read_text())
            assert proof["browser"]["release_tool"] == release_tool and proof["browser"]["company_id"] == args.company_id
            BACKUP_ROOT.mkdir(mode=0o700, exist_ok=True)
            deploy(stage, args.commit, release_modules, tables, review_checks=checks,
                   backup_root=BACKUP_ROOT)
        else:
            receipt = json.loads((stage / "deployed.json").read_text())
            current = modules(DATABASE)
            assert all(current[name] == value for name, value in receipt["versions"].items())
            inspect(Path(TARGET["config"]), DATABASE, get_user(TARGET["service"]), stage, args.company_id,
                    live=True, maquila=args.maquila)
            print("NURSERY_REVIEW_OK", receipt["versions"], flush=True)


if __name__ == "__main__":
    main()
