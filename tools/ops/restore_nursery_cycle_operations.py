"""Restore archived recipe stages from a pre-incident backup without recreating records."""

import argparse
from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path
import pwd
import re
import subprocess

from deploy_ecoplantas_pilot import assert_idle
from move_ecoplantas_to_development import (
    TARGET, config, dump, file_hash, get_user, modules, odoo, private_db,
    query, run, store_copy, write_config,
)
from test_nursery_development import ODOO, _neutralize


MARKER = "NURSERY_CYCLE_RESTORE_OK "
FLOW = """
import json
from lxml import etree

assert env.cr.dbname == DATABASE
company = env['res.company'].browse(COMPANY).exists()
assert company.active
cycles = env['step.nursery.cycle'].with_context(active_test=False).search([('company_id', '=', COMPANY)])
groups = {cycle.id: sorted(cycle.operation_ids.ids) for cycle in cycles if cycle.operation_ids}
assert groups
stage_ids = sorted({ident for group in groups.values() for ident in group})
stages = env['mrp.routing.workcenter'].with_context(active_test=False).browse(stage_ids).exists()
assert stages.ids == stage_ids
assert all(stage.bom_id.active and stage.bom_id.company_id == company for stage in stages)
current = [[stage.id, stage.bom_id.id, stage.workcenter_id.id, stage.sequence,
            stage.active, str(stage.write_date)] for stage in stages]
target = [row[0] for row in current if not row[4]]
assert target, 'No archived stages referenced by the selected company'
for ident, bom, center, seq, active, _ in current:
    if ident in target:
        assert HISTORIC.get(ident) == [bom, center, seq], f'Unconfirmed historical stage {ident}'
proof = {'cycles': {str(key): value for key, value in groups.items()}, 'stages': current, 'restore': target}
if EXPECTED is not None:
    assert proof == EXPECTED, 'Stages or cycle links changed after certification'
env.cr.execute('SELECT id FROM mrp_routing_workcenter WHERE id IN %s ORDER BY id FOR UPDATE NOWAIT', (tuple(target),))
stages.browse(target).write({'active': True})
env.flush_all()
manager = env.ref('step_nursery_operations.group_nursery_manager')
reviewer = (company.user_ids & manager.users).filtered(lambda person: person.id > 1 and person.active and not person.share)[:1]
assert reviewer
review = env(user=reviewer.id, su=False, context=dict(env.context, allowed_company_ids=company.ids))
menu = review.ref('step_nursery_operations.menu_nursery_cycle')
assert menu.id in review['ir.ui.menu']._visible_menu_ids()
model = review[menu.action.res_model]
form = etree.fromstring(model.get_view(view_type='form')['arch'])
assert form.xpath('//field[@name="operation_ids"]')
for cycle in model.browse(list(groups)):
    assert sorted(cycle.read(['operation_ids'])[0]['operation_ids']) == groups[cycle.id]
if APPLY:
    env.cr.commit()
else:
    env.cr.rollback()
print('NURSERY_CYCLE_RESTORE_OK ' + json.dumps(proof))
"""


def historical_stages(archive):
    output = subprocess.check_output(
        ["pg_restore", "--data-only", "-t", "mrp_routing_workcenter", "--file=-", str(archive)],
        text=True, encoding="utf8",
    )
    records = {}
    for line in output.splitlines():
        if line.startswith("COPY public.mrp_routing_workcenter ("):
            columns = line.split("(", 1)[1].split(")", 1)[0].split(", ")
            break
    else:
        raise AssertionError("The historical archive has no routing operations")
    fields = ("id", "bom_id", "workcenter_id", "sequence", "active")
    for line in output.splitlines():
        if not line or not line[0].isdigit():
            continue
        items = line.split("\t")
        ident, bom, center, sequence, active = (items[columns.index(field)] for field in fields)
        if active == "t" and bom != r"\N":
            records[int(ident)] = [int(bom), int(center), int(sequence)]
    return records


def exercise(conf, db, user, log, company, historical, *, expected=None, apply=False):
    settings = {"DATABASE": db, "COMPANY": company, "HISTORIC": historical,
                "EXPECTED": expected, "APPLY": apply}
    payload = "\n".join(f"{key} = {value!r}" for key, value in settings.items()) + "\n" + FLOW
    result = odoo(conf, db, user, ODOO, log, payload)
    proof = json.loads(next(line.removeprefix(MARKER) for line in result.splitlines() if line.startswith(MARKER)))
    return proof


def certify(stage, database, user, conf, company, historical):
    copy_db = "ECOPLANTAS_DEV_QA_" + stage.name
    account = pwd.getpwnam(user)
    stage.mkdir(mode=0o750)
    os.chown(stage, 0, account.pw_gid)
    cfg = config(conf)
    data = stage / "data"
    data.mkdir(mode=0o700)
    store_copy(cfg, database, data / "filestore" / copy_db)
    for path in (data, *data.rglob("*")):
        os.chown(path, account.pw_uid, account.pw_gid)
    cfg["options"].update(db_name=copy_db, dbfilter="^" + copy_db + "$", db_host="127.0.0.1",
                          data_dir=str(data), workers="0", max_cron_threads="0", list_db="False",
                          http_interface="127.0.0.1")
    copy_conf = stage / "copy.conf"
    write_config(cfg, copy_conf)
    os.chown(copy_conf, 0, account.pw_gid)
    copy_conf.chmod(0o640)
    dump(database, stage / "source.dump")
    role = cfg["options"]["db_user"]
    with private_db(copy_db, role, stage):
        run("sudo", "-u", "postgres", "createdb", "-O", role, copy_db)
        try:
            query(copy_db, "CREATE EXTENSION IF NOT EXISTS pg_trgm; CREATE EXTENSION IF NOT EXISTS unaccent;")
            with (stage / "source.dump").open("rb") as stream:
                run("sudo", "-u", "postgres", "pg_restore", "--no-owner", "--no-acl", "--no-comments",
                    "--role", role, "-d", copy_db, stdin=stream)
            query(copy_db, "UPDATE ir_cron SET active=false; UPDATE ir_mail_server SET active=false;")
            _neutralize(copy_conf, copy_db, user, stage)
            return exercise(copy_conf, copy_db, user, stage / "flow.log", company, historical)
        finally:
            run("sudo", "-u", "postgres", "dropdb", "--if-exists", copy_db)
            copy_conf.unlink()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("qa", "apply"))
    parser.add_argument("commit")
    parser.add_argument("--company", type=int, required=True)
    parser.add_argument("--archive", type=Path, required=True)
    args = parser.parse_args()
    assert os.geteuid() == 0 and re.fullmatch(r"[0-9a-f]{40}", args.commit)
    assert TARGET["database"] == "LAB_TAREAS" and TARGET["role"] == "qa"
    assert args.archive.resolve().is_relative_to(Path("/srv/odoo-data/managed-ticket-artifacts"))
    stage = Path("/srv/odoo-data/managed-ticket-artifacts/t344-cycle-stages") / ("ns" + args.commit[:10])
    stage.parent.mkdir(mode=0o711, exist_ok=True)
    database, service = TARGET["database"], TARGET["service"]
    user, conf = get_user(service), Path(TARGET["config"])
    historical = historical_stages(args.archive)
    with open("/run/lock/steps-environments.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        assert_idle()
        identity = {"commit": args.commit, "tool_sha256": file_hash(Path(__file__)),
                    "archive_sha256": file_hash(args.archive), "company": args.company,
                    "config_sha256": file_hash(conf), "modules": modules(database)}
        if args.action == "qa":
            proof = certify(stage, database, user, conf, args.company, historical)
            (stage / "qa.json").write_text(json.dumps({"identity": identity, "proof": proof}))
            print("NURSERY_CYCLE_QA_OK", len(proof["cycles"]), len(proof["restore"]), flush=True)
            return
        saved = json.loads((stage / "qa.json").read_text())
        assert identity == saved["identity"]
        backup = stage / datetime.now(timezone.utc).strftime("apply-%Y%m%dT%H%M%SZ")
        backup.mkdir(mode=0o700)
        run("systemctl", "stop", service)
        try:
            dump(database, backup / "development.dump")
            with (backup / "development.dump").open("rb") as stream:
                run("pg_restore", "--exit-on-error", "--file=/dev/null", stdin=stream)
            store_copy(config(conf), database, backup / "filestore")
            proof = exercise(conf, database, user, backup / "flow.log", args.company, historical,
                             expected=saved["proof"], apply=True)
            (backup / "applied.json").write_text(json.dumps(proof))
        finally:
            run("systemctl", "start", service)
        print("NURSERY_CYCLE_APPLIED", len(proof["cycles"]), len(proof["restore"]), backup, flush=True)


if __name__ == "__main__":
    main()
