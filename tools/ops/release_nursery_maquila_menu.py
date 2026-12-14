"""Certify and publish the Maquila navigation after the manufacturing review."""

import argparse
import fcntl
import json
import os
from pathlib import Path
import re

from release_nursery_review import (
    BACKUP_ROOT, CHECKS, DATABASE, HERE, MODULE, ODOO, PORTAL, PROTECTED_TABLES,
    TARGET, assert_idle, assert_versions, check, deploy, file_hash, get_user,
    inspect, modules, odoo,
)


TABLES = PROTECTED_TABLES + ("step_nursery_custody", "step_nursery_service_bill")
REVIEW_CHECKS = CHECKS | {"maquila_custody", "maquila_manufacturing", "maquila_billing"}
SHIFT_CHECKS = {"shift_plan_form", "worker_tray_lines"}
FRUIT_TAB_CHECK = "fruit_tab_by_company"


def verify(config, database, user, stage, company_id, *, live, shifts=False):
    inspect(config, database, user, stage, company_id, live=live)
    source = f"""
from lxml import etree
from odoo.tools.safe_eval import safe_eval

company = env['res.company'].browse({company_id})
operators = company.user_ids & env.ref('step_nursery_operations.group_nursery_operator').users
operators = operators.filtered(lambda user: user.active and not user.share)
operator = env(user=operators[:1].id, su=False, context=dict(env.context, allowed_company_ids=company.ids))
parent = operator.ref('step_nursery_operations.menu_nursery_maquila')
visible = operator['ir.ui.menu']._visible_menu_ids()
assert parent.id in visible
for name, model, required_field in (
    ('custody', 'step.nursery.custody', 'owner_id'),
    ('maquila_manufacturing', 'mrp.production', 'step_nursery_custody_id'),
):
    menu = operator.ref('step_nursery_operations.menu_nursery_' + name)
    assert menu.parent_id == parent and menu.id in visible and menu.action.res_model == model, name
    target = operator[model]
    form = etree.fromstring(target.get_view(view_type='form')['arch'])
    assert form.xpath("//field[@name=$name]", name=required_field), (model, required_field)
    if menu.action.domain:
        target.search(safe_eval(menu.action.domain), limit=1).read(['display_name'])
group = env.ref('account.group_account_invoice')
billing_menu = env.ref('step_nursery_operations.menu_nursery_service_bill')
assert billing_menu.parent_id == parent and group in billing_menu.groups_id
biller = (operators & group.users)[:1]
if biller:
    billing = env(user=biller.id, su=False, context=operator.context)
    assert billing_menu.id in billing['ir.ui.menu']._visible_menu_ids()
else:
    billing = env(context=operator.context)
assert billing_menu.action.res_model == 'step.nursery.service.bill'
form = etree.fromstring(billing[billing_menu.action.res_model].get_view(view_type='form')['arch'])
assert form.xpath("//field[@name='partner_id']") and form.xpath("//button[@name='action_create_invoice']")
if {shifts!r}:
    managers = company.user_ids & env.ref('mrp.group_mrp_manager').users
    managers = managers.filtered(lambda user: user.active and not user.share)
    assert managers, 'Select an existing nursery reviewer with access to work order time tracking'
    planner = env(user=managers[:1].id, su=False, context=operator.context)
    view = planner.ref('mrp.mrp_production_workorder_form_view_inherit')
    form = etree.fromstring(planner['mrp.workorder'].get_view(view_id=view.id, view_type='form')['arch'])
    for field in ('step_nursery_shift_count', 'step_nursery_shift_hours', 'step_nursery_expected_hours',
                  'step_nursery_expected_days'):
        assert form.xpath("//field[@name=$name]", name=field), field
    details = form.xpath("//page[@name='time_tracking']//list")[0]
    for field in ('step_nursery_shift_number', 'step_nursery_hours_worked', 'step_nursery_tray_product_id',
                  'step_nursery_tray_qty'):
        assert details.xpath("./field[@name=$name]", name=field), field
print('NURSERY_MAQUILA_OK')
env.cr.rollback()
"""
    log = stage / ("maquila-live.log" if live else "maquila-copy.log")
    odoo(config, database, user, ODOO, log, source)
    assert "NURSERY_MAQUILA_OK" in log.read_text()


def verify_fruit_tab(config, database, user, stage, company_id, *, live=False, apply=False):
    source = f"""
from lxml import etree
from odoo.tools.safe_eval import safe_eval

company = env['res.company'].browse({company_id}).exists()
assert company and company.active
companies = env['res.company'].search([('id', '!=', company.id)])
previous = companies.mapped('step_nursery_company')
if not {live!r} or {apply!r}:
    company.step_nursery_company = True
assert company.step_nursery_company
assert companies.mapped('step_nursery_company') == previous
manager_group = env.ref('mrp.group_mrp_manager')
reviewer = (company.user_ids & manager_group.users).filtered(lambda u: u.active and not u.share)[:1]
assert reviewer
review = env(user=reviewer.id, su=False, context=dict(env.context, allowed_company_ids=company.ids))
orders = review['mrp.production']
order = orders.search([('company_id', '=', company.id)], limit=1)
assert order, 'A real manufacturing order is required for the company under review'
form = etree.fromstring(orders.get_view(view_type='form')['arch'])
page, = form.xpath("//page[@name='step_packing_fruit']")
assert form.xpath("//field[@name='step_nursery_company'][@invisible='1']")
rule = page.get('invisible')
assert safe_eval(rule, order.read(['step_nursery_company'])[0])
control = env['mrp.production'].search([('company_id', 'in', companies.filtered(
    lambda record: not record.step_nursery_company).ids)], limit=1)
assert control and not safe_eval(rule, control.read(['step_nursery_company'])[0])
settings = env['res.company'].get_view(view_type='form')['arch']
assert 'step_nursery_company' in settings
if {apply!r}:
    env.cr.commit()
else:
    env.cr.rollback()
print('NURSERY_FRUIT_TAB_OK')
"""
    log = stage / ("fruit-tab-live.log" if live else "fruit-tab-copy.log")
    odoo(config, database, user, ODOO, log, source)
    assert "NURSERY_FRUIT_TAB_OK" in log.read_text()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("qa", "deploy", "verify"))
    parser.add_argument("commit")
    parser.add_argument("--company-id", type=int, required=True)
    parser.add_argument("--shifts", action="store_true")
    parser.add_argument("--fruit-tab", action="store_true")
    args = parser.parse_args()
    assert os.geteuid() == 0 and re.fullmatch(r"[a-f0-9]{40}", args.commit)
    assert (TARGET["database"], TARGET["role"], TARGET["url"]) == (DATABASE, "qa", PORTAL)
    shifts = args.shifts or args.fruit_tab
    run_id = ("ft" if args.fruit_tab else "sh" if shifts else "mq") + args.commit[:8]
    if shifts:
        validation_root = Path("/srv/odoo-data/managed-ticket-artifacts/nursery-shift-validation")
        assert validation_root.parent.is_dir() and os.path.ismount("/srv/odoo-data")
        validation_root.mkdir(mode=0o711, exist_ok=True)
    else:
        validation_root = Path("/opt/steps-validation")
    stage = validation_root / ("nursery-dev_" + run_id)
    release_modules = (MODULE,)
    checks = REVIEW_CHECKS | SHIFT_CHECKS if shifts else REVIEW_CHECKS
    if args.fruit_tab:
        checks = checks | {FRUIT_TAB_CHECK}
    protected = TABLES + (("mrp_workcenter_productivity",) if shifts else ())
    tools = {name: file_hash(HERE / name)
             for name in (Path(__file__).name, "release_nursery_review.py")}
    with open("/run/lock/steps-environments.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        assert_idle()
        if args.action == "qa":
            initial, _ = assert_versions(DATABASE, HERE.parents[1], release_modules)
            allowed_versions = {"18.0.1.5.0", "18.0.1.5.1"} if shifts else {"18.0.1.5.0"}
            if args.fruit_tab:
                allowed_versions = {"18.0.1.6.0"}
            assert initial[MODULE] in allowed_versions
            assert initial["step_nursery_shared_costs"] == "18.0.1.2.0"

            def review(config, database, user, folder, _port):
                verify(config, database, user, folder, args.company_id, live=False, shifts=shifts)
                if args.fruit_tab:
                    verify_fruit_tab(config, database, user, folder, args.company_id)
                assert modules(DATABASE) == initial
                return {"passed": sorted(checks), "source_modules": initial,
                        "company_id": args.company_id, "release_tools": tools}

            check(run_id, commit=args.commit, upgrade_modules=release_modules,
                  review=review, protected_tables=protected, validation_root=validation_root)
        elif args.action == "deploy":
            proof = json.loads((stage / "result.json").read_text())["browser"]
            assert proof["release_tools"] == tools and proof["company_id"] == args.company_id
            BACKUP_ROOT.mkdir(mode=0o700, exist_ok=True)
            if not args.fruit_tab or not (stage / "deployed.json").exists():
                deploy(stage, args.commit, release_modules, protected, review_checks=checks, backup_root=BACKUP_ROOT)
            if args.fruit_tab:
                receipt = json.loads((stage / "deployed.json").read_text())
                assert receipt["commit"] == args.commit and modules(DATABASE)[MODULE] == receipt["versions"][MODULE]
                verify_fruit_tab(Path(TARGET["config"]), DATABASE, get_user(TARGET["service"]), stage,
                                 args.company_id, live=True, apply=True)
        else:
            receipt = json.loads((stage / "deployed.json").read_text())
            assert modules(DATABASE)[MODULE] == receipt["versions"][MODULE]
            verify(Path(TARGET["config"]), DATABASE, get_user(TARGET["service"]), stage, args.company_id,
                   live=True, shifts=shifts)
            if args.fruit_tab:
                verify_fruit_tab(Path(TARGET["config"]), DATABASE, get_user(TARGET["service"]), stage,
                                 args.company_id, live=True)
            print("NURSERY_MAQUILA_OK", receipt["versions"], flush=True)


if __name__ == "__main__":
    main()
