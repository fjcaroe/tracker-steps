"""Review the operational panel on an isolated copy of Desarrollo."""

import argparse
import fcntl
import os
import re

from release_nursery_navigation import TABLES
from release_nursery_review import (
    BACKUP_ROOT, DATABASE, HERE, MODULE, ODOO, PORTAL, TARGET,
    assert_idle, assert_versions, check, modules, odoo,
)


def review(config, database, user, stage, company_id):
    source = f"""
company = env['res.company'].browse({company_id}).exists()
assert company.step_nursery_company
operators = company.user_ids & env.ref('{MODULE}.group_nursery_operator').users
reviewer = (operators & env.ref('account.group_account_manager').users).filtered(
    lambda user: user.active and not user.share
)[:1]
assert reviewer
review = env(user=reviewer.id, su=False, context=dict(env.context, allowed_company_ids=company.ids,
                                                   lang='en_US', tz='America/Santiago'))
menu = review.ref('{MODULE}.menu_nursery_operational_panel')
assert menu.id in review['ir.ui.menu']._visible_menu_ids()
model = review[menu.action.res_model]
form = model.get_view(view_id=menu.action.view_id.id, view_type='form')['arch']
for field in ('period', 'season_id', 'partner_id', 'production_id', 'species_id', 'action_refresh'):
    assert field in form
mo = review['mrp.production'].search([('company_id', '=', company.id), ('state', '!=', 'cancel'),
    '|', ('step_nursery_order', '=', True), ('step_nursery_plan_ids', '!=', False)], limit=1)
assert mo
panel = model.create({{'period': 'week', 'production_id': mo.id}})
assert panel.action_refresh()['res_id'] == panel.id
for title in ('Producción', 'Planificación', 'Costos', 'Calidad', 'Ocupación de invernaderos',
              'Costo por bandeja', 'Pérdidas · Siembra', 'Estándar'):
    assert title in panel.panel, title
env.cr.rollback()
print('NURSERY_PANEL_REVIEW_VERIFIED')
"""
    log = stage / "operational-panel-copy.log"
    assert "NURSERY_PANEL_REVIEW_VERIFIED" in odoo(config, database, user, ODOO, log, source)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("commit")
    parser.add_argument("--company-id", type=int, required=True)
    args = parser.parse_args()
    assert os.geteuid() == 0 and re.fullmatch(r"[a-f0-9]{40}", args.commit)
    assert (TARGET["database"], TARGET["role"], TARGET["url"]) == (DATABASE, "qa", PORTAL)
    assert os.path.ismount("/srv/odoo-data")
    validation = BACKUP_ROOT.with_name("nursery-panel-formulas-validation")
    validation.mkdir(mode=0o711, exist_ok=True)
    run_id = "np" + args.commit[:8]
    release_modules = (MODULE,)
    with open("/run/lock/steps-environments.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        assert_idle()
        installed, _ = assert_versions(DATABASE, HERE.parents[1], release_modules)

        def verify(config, db, user, work, _port):
            review(config, db, user, work, args.company_id)
            assert modules(DATABASE) == installed
            return {"passed": ["panel_menu", "panel_form", "panel_filters", "panel_refresh"],
                    "source_modules": installed, "company_id": args.company_id}

        check(run_id, commit=args.commit, upgrade_modules=release_modules, review=verify,
              protected_tables=TABLES, validation_root=validation)


if __name__ == "__main__":
    main()
