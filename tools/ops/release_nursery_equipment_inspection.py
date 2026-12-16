"""Certify the nursery equipment and inspection forms in Desarrollo."""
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


CHECKS = {"equipment_form", "inspection_form"}
TABLES = tuple(dict.fromkeys((
    *PROTECTED_TABLES, "maintenance_equipment", "quality_check", "quality_point",
    "step_nursery_quality_measurement", "step_nursery_quality_point_variable",
)))


def verify(config, database, user, stage, company_id, *, exercise):
    source = f"""
from lxml import etree
from math import isclose
from odoo.exceptions import ValidationError

company = env['res.company'].browse({company_id}).exists()
assert company.step_nursery_company

def profile(group):
    reviewers = (env.ref(group).users & company.user_ids)
    reviewer = reviewers.filtered(lambda item: item.id > 1 and item.active and not item.share)[:1]
    assert reviewer, group
    return env(user=reviewer.id, su=False, context=dict(env.context, allowed_company_ids=company.ids))

nursery = profile('step_nursery_operations.group_nursery_manager')
menu = nursery.ref('step_nursery_operations.menu_nursery_equipment')
centers = nursery.ref('step_nursery_operations.menu_nursery_workcenters')
assert menu.parent_id == centers.parent_id and menu.sequence == centers.sequence + 1
assert menu.id in nursery['ir.ui.menu']._visible_menu_ids()
assert menu.action.res_model == 'maintenance.equipment'
equipment = nursery[menu.action.res_model].with_context(lang='en_US').search([
    ('company_id', '=', company.id), ('name', '=', 'Sembradora 2'),
])
equipment.ensure_one()
form = etree.fromstring(equipment.get_view(view_type='form')['arch'])
for name in ('step_nursery_capacity_per_hour', 'step_nursery_capacity_uom_id'):
    assert form.xpath('//sheet//field[@name=$name and not(ancestor::notebook)]', name=name)
units = nursery['uom.uom']
tray = units.search([('step_quality_basis', '=', 'tray')], limit=1)
assert tray
if {exercise!r}:
    equipment.write({{'step_nursery_capacity_per_hour': 700, 'step_nursery_capacity_uom_id': tray.id}})
    equipment.invalidate_recordset()
    assert equipment.step_nursery_capacity_per_hour == 700 and equipment.step_nursery_capacity_uom_id == tray
    for values in ({{'step_nursery_capacity_per_hour': -1}}, {{'step_nursery_capacity_uom_id': False}}):
        try:
            with env.cr.savepoint():
                equipment.write(values)
        except ValidationError:
            pass
        else:
            raise AssertionError('Invalid equipment capacity was accepted')

quality = profile('quality.group_quality_manager')
menu = quality.ref('quality_control.menu_quality_checks')
assert menu.id in quality['ir.ui.menu']._visible_menu_ids()
assert menu.action.res_model == 'quality.check'
checks = quality[menu.action.res_model]
target = checks.search([('name', '=', 'QC00003'), ('company_id', '=', company.id)])
target.ensure_one()
assert target.step_nursery_quality and target.point_id.name == 'QCP00004'
form = etree.fromstring(checks.get_view(view_type='form')['arch'])
assert form.xpath("//page[@name='nursery_measurements']//field[@name='measurement_uom_id']"
                  "/following-sibling::field[not(@column_invisible='True')][1][@name='variable_id']")
lines = target.step_nursery_measurement_ids
example = lines.filtered(lambda line: line.sample_plants == 1000 and line.failure_qty == 85)[:1]
assert example and isclose(example.failure_rate, 0.085), 'QC00003 must show 8.5% for 85 of 1000'
assert example.allowed_variable_ids == target.point_id.step_nursery_variable_ids.variable_id
if {exercise!r}:
    configuration = quality['step.nursery.quality.point.variable']
    configured = configuration.search([
        ('company_id', '=', company.id), ('point_id.name', '=', 'QCP00003'),
    ], limit=1)
    assert configured
    variable = configured.variable_id
    if variable not in example.allowed_variable_ids:
        configuration.create({{'point_id': target.point_id.id, 'variable_id': variable.id}})
    state = target.quality_state
    example.variable_id = variable
    assert example.variable_id == variable and isclose(example.failure_rate, 0.085)
    example.write({{'measurement_uom_id': tray.id, 'sample_trays': 5, 'failure_qty': 2}})
    assert isclose(example.failure_rate, 0.4) and target.quality_state == state

env.cr.rollback()
print('NURSERY_EQUIPMENT_INSPECTION_OK')
"""
    name = "forms-copy.log" if exercise else "forms-live.log"
    assert "NURSERY_EQUIPMENT_INSPECTION_OK" in odoo(config, database, user, ODOO, stage / name, source)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("qa", "deploy", "verify"))
    parser.add_argument("commit")
    parser.add_argument("--company-id", type=int, required=True)
    args = parser.parse_args()
    assert os.geteuid() == 0 and re.fullmatch(r"[a-f0-9]{40}", args.commit)
    assert TARGET["database"] == DATABASE and TARGET["role"] == "qa"
    run_id = "ei" + args.commit[:8]
    root = BACKUP_ROOT.with_name("nursery-equipment-inspection")
    root.mkdir(mode=0o711, exist_ok=True)
    stage = root / ("nursery-dev_" + run_id)
    identity = {"company_id": args.company_id, "release_tool": file_hash(Path(__file__))}

    with open("/run/lock/steps-environments.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        assert_idle()
        if args.action == "qa":
            before, _ = assert_versions(DATABASE, Path(__file__).resolve().parents[2], (MODULE,))

            def review(config, database, user, folder, _port):
                verify(config, database, user, folder, args.company_id, exercise=True)
                assert modules(DATABASE) == before
                return {"passed": sorted(CHECKS), "source_modules": before, **identity}

            check(run_id, commit=args.commit, upgrade_modules=(MODULE,), review=review,
                  protected_tables=TABLES, validation_root=root)
        else:
            proof = json.loads((stage / "result.json").read_text())
            assert proof["commit"] == args.commit
            assert all(proof["browser"][key] == value for key, value in identity.items())
            if args.action == "deploy":
                deploy(stage, args.commit, (MODULE,), TABLES, review_checks=CHECKS, backup_root=root)
            receipt = json.loads((stage / "deployed.json").read_text())
            assert receipt["commit"] == args.commit and modules(DATABASE)[MODULE] == receipt["versions"][MODULE]
            verify(Path(TARGET["config"]), DATABASE, get_user(TARGET["service"]), stage,
                   args.company_id, exercise=False)
            print("NURSERY_EQUIPMENT_INSPECTION_VERIFIED", json.dumps(receipt), flush=True)


if __name__ == "__main__":
    main()
