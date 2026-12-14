"""Certify and publish the nursery menu reorganization in Desarrollo."""

import argparse
import fcntl
import json
import os
from pathlib import Path
import re

from release_nursery_review import (
    BACKUP_ROOT, DATABASE, HERE, MODULE, ODOO, PORTAL, PROTECTED_TABLES, TARGET,
    assert_idle, assert_versions, check, deploy, file_hash, get_user, modules, odoo,
)


TABLES = PROTECTED_TABLES + (
    "step_nursery_batch_allocation", "step_nursery_batch_allocation_line", "step_nursery_cost_measure",
)
CHECKS = {"nursery_menus", "native_action_forms", "shared_cost_flow", "accounting_menu_permissions"}


def verify(config, database, user, stage, company_id, run_id, *, live):
    source = f"""
company = env['res.company'].browse({company_id}).exists()
assert company.step_nursery_company
operators = company.user_ids & env.ref('{MODULE}.group_nursery_operator').users
operators = operators.filtered(lambda user: user.active and not user.share)
manager_group = env.ref('account.group_account_manager')
account_group = env.ref('account.group_account_user')
manager = (operators & manager_group.users)[:1]
assert manager, 'The company needs an existing Nursery and Accounting manager reviewer'
context = dict(env.context, allowed_company_ids=company.ids, lang='en_US')
review = env(user=manager.id, su=False, context=context)
menus = review['ir.ui.menu'].load_menus(False)

def nursery(name):
    return review.ref('{MODULE}.menu_nursery_' + name)

def child(menu, parent, name):
    assert menu.name == name and menu.id in menus[parent.id]['children'], (menu.name, parent.name)

def open_action(menu):
    action = menu.action
    model = review[action.res_model]
    views = model.get_views(action.views, options={{'action_id': action.id}})['views']
    assert 'list' in views and 'form' in views, menu.name
    return model, views['form']['arch']

for group, title, entries in (
    ('masters', 'Maestros', (
        ('recipes', 'Recetas'), ('customers', 'Clientes'),
    )),
    ('configuration', 'Configuraciones', (
        ('cycle', 'Ciclos de siembra'), ('recipe_stages', 'Etapas de recetas'),
        ('growing_locations', 'Naves o mesones'), ('workcenters', 'Centros de trabajo'),
    )),
):
    parent = nursery(group)
    child(parent, nursery('root'), title)
    for key, label in entries:
        menu = nursery(key)
        child(menu, parent, label)
        open_action(menu)

costs = nursery('costs')
shared = nursery('shared_costs')
batch = nursery('batch_allocations')
child(costs, nursery('root'), 'Costos')
child(batch, costs, 'Gastos por lotes')
child(shared, costs, 'Costos compartidos')
original = review.ref('step_nursery_shared_costs.menu_cost_root')
assert shared.groups_id == original.groups_id == account_group | manager_group
assert batch.groups_id == account_group
batch_model, batch_form = open_action(batch)
assert batch_model._name == 'step.nursery.batch.allocation' and 'production_id' in batch_form

for key, title in (
    ('run', 'Repartos semanales'), ('center', 'Centros de costo'),
    ('driver', 'Drivers de costeo'), ('measure', 'Carga semanal'),
):
    menu = nursery('cost_' + key)
    existing = review.ref('step_nursery_shared_costs.menu_cost_' + key)
    child(menu, shared, title)
    assert existing.parent_id == original and menu.action == existing.action and menu.groups_id == existing.groups_id
    model, form = open_action(menu)
    if key == 'run':
        run_model = model
        assert all(button in form for button in ('action_preview', 'action_confirm', 'action_reverse'))

for operator in operators - (account_group | manager_group).users:
    restricted = env(user=operator.id, su=False, context=context)['ir.ui.menu'].load_menus(False)
    assert costs.id not in restricted and shared.id not in restricted
confirmed = run_model.browse({run_id}).exists()
assert confirmed.company_id == company and confirmed.state == 'done' and confirmed.item_ids
if not {live!r}:
    amount = confirmed.cost_total
    entries = len(confirmed.item_ids)
    confirmed.action_reverse()
    repeat = run_model.create({{'parent_id': confirmed.parent_id.id, 'week_start': confirmed.week_start}})
    repeat.action_preview()
    assert repeat.line_ids and company.currency_id.compare_amounts(repeat.cost_total, amount) == 0
    repeat.action_confirm()
    assert repeat.state == 'done' and len(repeat.item_ids) == entries
env.cr.rollback()
print('NURSERY_NAVIGATION_VERIFIED')
"""
    log = stage / ("navigation-live.log" if live else "navigation-copy.log")
    assert "NURSERY_NAVIGATION_VERIFIED" in odoo(config, database, user, ODOO, log, source)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("qa", "deploy", "verify"))
    parser.add_argument("commit")
    parser.add_argument("--company-id", type=int, required=True)
    parser.add_argument("--cost-run-id", type=int, required=True)
    args = parser.parse_args()
    assert os.geteuid() == 0 and re.fullmatch(r"[a-f0-9]{40}", args.commit)
    assert (TARGET["database"], TARGET["role"], TARGET["url"]) == (DATABASE, "qa", PORTAL)
    assert os.path.ismount("/srv/odoo-data")
    validation = BACKUP_ROOT.with_name("nursery-navigation-validation")
    validation.mkdir(mode=0o711, exist_ok=True)
    run_id = "nm" + args.commit[:8]
    stage = validation / ("nursery-dev_" + run_id)
    release_modules = (MODULE,)
    identity = {"company_id": args.company_id, "cost_run_id": args.cost_run_id,
                "tool_sha256": file_hash(Path(__file__))}
    with open("/run/lock/steps-environments.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        assert_idle()
        if args.action == "qa":
            installed, _ = assert_versions(DATABASE, HERE.parents[1], release_modules)

            def review(config, db, user, work, _port):
                verify(config, db, user, work, args.company_id, args.cost_run_id, live=False)
                assert modules(DATABASE) == installed
                return {"passed": sorted(CHECKS), "source_modules": installed, **identity}

            check(run_id, commit=args.commit, upgrade_modules=release_modules, review=review,
                  protected_tables=TABLES, validation_root=validation)
        else:
            proof = json.loads((stage / "result.json").read_text())
            assert proof["commit"] == args.commit
            assert all(proof["browser"][key] == value for key, value in identity.items())
            if args.action == "deploy":
                BACKUP_ROOT.mkdir(mode=0o700, exist_ok=True)
                deploy(stage, args.commit, release_modules, TABLES, review_checks=CHECKS, backup_root=BACKUP_ROOT)
            receipt = json.loads((stage / "deployed.json").read_text())
            assert receipt["commit"] == args.commit and modules(DATABASE)[MODULE] == receipt["versions"][MODULE]
            verify(Path(TARGET["config"]), DATABASE, get_user(TARGET["service"]), stage,
                   args.company_id, args.cost_run_id, live=True)
            print("NURSERY_NAVIGATION_VERIFIED", receipt["versions"], flush=True)


if __name__ == "__main__":
    main()
