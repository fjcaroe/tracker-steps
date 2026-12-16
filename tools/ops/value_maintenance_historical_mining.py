"""Certify and apply a named mining maintenance valuation using the approved product cost."""
import argparse
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil

from migrate_mining_to_community import COMMUNITY, LIVE, LIVE_CONFIG, config, installed, isolated
from provision_mining_logistics import LOCK, ODOO_USER, ROOT, pg, run
from release_mining_operations import data_digest
from release_mining_policy import backup, cfg_digest, live_options


MARKER = "MINING_MAINTENANCE_VALUED "
FLOW = """
import json

assert env.cr.dbname == DATABASE and DATABASE.startswith("MINERIA_T")
env.cr.execute('''
    SELECT m.id
      FROM stock_move m
      JOIN stock_picking p ON p.id = m.picking_id
      JOIN product_product pp ON pp.id = m.product_id
     WHERE p.name IN %s AND p.company_id = %s
     ORDER BY m.id
       FOR UPDATE OF m, p, pp NOWAIT
''', (tuple(FOLIOS), COMPANY))
move_ids = [row[0] for row in env.cr.fetchall()]
moves = env["stock.move"].browse(move_ids)
assert len(moves) == len(FOLIOS)
assert sorted(moves.picking_id.mapped("name")) == FOLIOS
assert len(moves.product_id) == 1, "The approved cost must concern one product"
proof = []
for move in moves:
    picking = move.picking_id
    request = picking.mining_maintenance_request_id
    assert move.company_id.id == picking.company_id.id == request.company_id.id == COMPANY
    assert request and request.equipment_id
    assert move.state == picking.state == "done" and not move.scrapped and not picking.return_id
    assert picking.picking_type_id.mining_maintenance_dispatch
    assert not move.origin_returned_move_id
    quantity = move._mining_owned_quantity()
    unit_cost = move.product_id.with_company(move.company_id).standard_price
    value = move.company_id.currency_id.round(quantity * unit_cost)
    assert quantity > 0 and unit_cost > 0 and value > 0
    proof.append({"move": move.id, "request": request.id, "product": move.product_id.id,
                  "folio": picking.name, "quantity": quantity, "unit_cost": unit_cost, "value": value})
if EXPECTED is not None:
    assert proof == EXPECTED, "The company price, quantities or selected records changed after QA"


def business_snapshot():
    env.cr.execute('''
        SELECT md5(jsonb_agg(to_jsonb(m) - ARRAY['step_maintenance_value','write_date','write_uid']
                             ORDER BY id)::text)
          FROM stock_move m WHERE id IN %s
    ''', (tuple(moves.ids),))
    unchanged_moves = env.cr.fetchone()[0]
    env.cr.execute('''
        SELECT md5(jsonb_agg(to_jsonb(q) ORDER BY id)::text) FROM stock_quant q
         WHERE company_id = %s AND product_id = %s
    ''', (COMPANY, moves.product_id.id))
    quants = env.cr.fetchone()[0]
    env.cr.execute('''
        SELECT count(*), coalesce(sum(value), 0) FROM stock_valuation_layer WHERE stock_move_id IN %s
    ''', (tuple(moves.ids),))
    layers = env.cr.fetchone()
    return unchanged_moves, quants, layers


before = business_snapshot()
# These selected internal moves have no recorded inventory valuation.
assert before[2][0] == 0
for move, item in zip(moves, proof):
    env.cr.execute("SELECT step_maintenance_value FROM stock_move WHERE id = %s", (move.id,))
    current = env.cr.fetchone()[0]
    assert current is None or current == item["value"], "A different cost already exists"
    if current is None:
        move._store_mining_maintenance_value()
    assert move.step_maintenance_value == item["value"]
env.flush_all()
assert business_snapshot() == before
company = env["res.company"].browse(COMPANY)
managers = (company.user_ids & env.ref("maintenance.group_equipment_manager").users)
reviewer = managers.filtered(lambda user: user.id > 1 and user.active and not user.share)[:1]
assert reviewer
report = env(user=reviewer.id, su=False, context=dict(env.context, allowed_company_ids=company.ids))[
    "step.maintenance.report"
]
for move, item in zip(moves, proof):
    row = report.browse(move.id * 4 + 3)
    row.check_access("read")
    assert row.kind == "spare" and row.request_id.id == item["request"]
    assert row.spare_cost == item["value"] and row.unvalued_moves == 0
if COMMIT:
    env.cr.commit()
else:
    env.cr.rollback()
print("MINING_MAINTENANCE_VALUED " + json.dumps(proof), flush=True)
"""


def verify(database, cfg, log, folios, company, *, expected=None, commit=False):
    assert (database == LIVE) == commit
    settings = {"DATABASE": database, "FOLIOS": folios, "COMPANY": company,
                "EXPECTED": expected, "COMMIT": commit}
    payload = "\n".join(f"{name} = {value!r}" for name, value in settings.items()) + "\n" + FLOW
    isolated(COMMUNITY, cfg, database.lower() + "-historic-value", log,
             "shell", "-d", database, "--no-http", "--log-level=error", payload=payload)
    line = next(line for line in log.read_text(encoding="utf8").splitlines() if line.startswith(MARKER))
    return json.loads(line.removeprefix(MARKER))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("qa", "apply"))
    parser.add_argument("commit")
    parser.add_argument("--company", type=int, required=True)
    parser.add_argument("--folio", action="append", required=True)
    args = parser.parse_args()
    assert os.geteuid() == 0 and os.uname().nodename == "odoo-new"
    assert re.fullmatch(r"[0-9a-f]{40}", args.commit)
    folios = sorted(set(args.folio))
    assert folios and len(folios) == len(args.folio)
    assert all(re.fullmatch(r"[A-Z0-9]+/[A-Z0-9]+/\d+", item) for item in folios)
    stage = ROOT / ("t340-historical-" + args.commit[:12])
    identity = {"commit": args.commit, "tool_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                "company": args.company, "folios": folios}

    os.umask(0o077)
    with open(LOCK, "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        installed_versions = installed(LIVE)
        assert installed_versions["step_maintenance_report"][0] == "18.0.1.0.0"
        active_config = cfg_digest()
        if args.action == "qa":
            stage.mkdir(mode=0o711)
            stage.chmod(0o711)
            baseline = backup(stage)
            database = "MINERIA_T340_HIST_QA_" + args.commit[:10].upper()
            data = stage / "data"
            files = data / "filestore" / database
            files.parent.mkdir(parents=True)
            shutil.copytree(stage / "source-files", files)
            run("chown", "-R", f"{ODOO_USER}:{ODOO_USER}", data)
            conf = data / "qa.conf"
            config(conf, data, database, 8156, live_options()["addons_path"])
            pg("createdb", "-O", ODOO_USER, database)
            try:
                with (stage / "source.dump").open("rb") as stream:
                    pg("pg_restore", "--exit-on-error", "-d", database, stdin=stream)
                assert installed(database) == installed_versions and data_digest(database) == baseline
                proof = verify(database, conf, stage / "flow.log", folios, args.company)
                assert data_digest(database) == baseline and cfg_digest() == active_config
            finally:
                pg("dropdb", "--if-exists", database)
            (stage / "qa.json").write_text(json.dumps(dict(identity, entries=proof, config=active_config)), encoding="utf8")
            print("HISTORICAL_QA_OK", stage, len(proof), flush=True)
        else:
            proof = json.loads((stage / "qa.json").read_text(encoding="utf8"))
            assert all(proof[key] == value for key, value in identity.items())
            assert proof["config"] == active_config
            stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            work = stage / ("apply-" + stamp)
            work.mkdir(mode=0o700)
            baseline = backup(work)
            with (work / "source.dump").open("rb") as stream:
                pg("pg_restore", "--exit-on-error", "--file=/dev/null", stdin=stream)
            assert data_digest(LIVE) == baseline and cfg_digest() == active_config
            checked = verify(LIVE, LIVE_CONFIG, work / "live.log", folios, args.company,
                             expected=proof["entries"], commit=True)
            assert installed(LIVE) == installed_versions and cfg_digest() == active_config
            (work / "applied.json").write_text(json.dumps(dict(identity, entries=checked)), encoding="utf8")
            print("HISTORICAL_APPLIED", work, len(checked), flush=True)


if __name__ == "__main__":
    main()
