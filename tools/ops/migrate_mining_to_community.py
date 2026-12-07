"""Convert the T288 Development database in isolation, then switch to the certified copy."""

import configparser
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sys
from xml.etree import ElementTree

from provision_mining_logistics import DATABASES, LOCK, MODULE, ODOO_USER, PG, ROOT, SERVICE, pg, run
from release_mining_workspace import source_hash, wait_for_login


HERE = Path(__file__).resolve().parent
COMMUNITY = Path("/opt/steps-validation/community-foundation-final-20261027/community-runtime")
PIN = "4b4efe68291d6def5bb7d2e1f2b829e0cda577d4"
ENTERPRISE = Path("/opt/odoo18")
LIVE = DATABASES["publish"]
LIVE_CONFIG = ROOT / "publish/odoo.conf"
DROPIN = Path("/etc/systemd/system") / f"{SERVICE}.d/50-community.conf"
QA_PORT = 8124
OLD = "18.0.1.1.0"
NEW = "18.0.1.2.0"

# Verify operational identity and values without exporting business rows or credentials.
CHECKS = {
    "purchase_order": "id,name,company_id,partner_id,partner_ref,origin,state,currency_id,amount_total",
    "purchase_order_line": "id,order_id,product_id,product_qty,qty_received,price_unit",
    "stock_picking": "id,name,origin,state,company_id,picking_type_id,location_id,location_dest_id,date_done,mining_quarantine_reason,mining_maintenance_request_id",
    "stock_picking_type": "id,sequence_code,code,warehouse_id,default_location_src_id,default_location_dest_id,mining_quarantine_receipt,mining_maintenance_dispatch",
    "stock_move": "id,picking_id,product_id,product_uom_qty,quantity,state,location_id,location_dest_id",
    "stock_move_line": "id,move_id,picking_id,product_id,quantity,lot_id,location_id,location_dest_id",
    "stock_quant": "id,product_id,company_id,location_id,lot_id,owner_id,package_id,quantity,reserved_quantity",
    "stock_valuation_layer": "id,company_id,product_id,stock_move_id,quantity,value,remaining_qty,remaining_value",
    "stock_location": "id,name,location_id,company_id,usage",
    "maintenance_request": "id,name,company_id,equipment_id,owner_user_id,user_id,stage_id,request_date,close_date,archive,description",
    "maintenance_equipment": "id,name,company_id,category_id,serial_no",
    "product_product": "id,default_code,barcode,product_tmpl_id,active",
    "product_template": "id,name,company_id,uom_id,list_price,active",
    "account_move": "id,name,company_id,partner_id,state,move_type,date,amount_total",
    "account_move_line": "id,move_id,account_id,company_id,product_id,debit,credit,balance",
    "res_users": "id,login,active,password,partner_id,company_id",
    "res_partner": "id,name,email,active,company_id",
    "res_company": "id,name,partner_id,currency_id",
}
DOCUMENT_MODELS = (
    "'purchase.order','stock.picking','maintenance.request','maintenance.equipment',"
    "'product.template','product.product'"
)


def query(database, sql):
    return pg("psql", "-XAt", "-v", "ON_ERROR_STOP=1", database, "-c", sql,
              capture_output=True, text=True).stdout.strip()


def fingerprint(database, filestore):
    tables = {}
    for table, columns in CHECKS.items():
        tables[table] = query(database,
            "SELECT count(*) || ':' || md5(coalesce(jsonb_agg(row_t ORDER BY id)::text, '[]')) "
            f"FROM (SELECT {columns} FROM {table}) row_t")
    extras = {
        "sample_ids": "SELECT module,name,model,res_id FROM ir_model_data WHERE module='steps_mining_demo' ORDER BY name",
        "companies": "SELECT cid,user_id FROM res_company_users_rel ORDER BY cid,user_id",
        "groups": """SELECT rel.uid, data.module, data.name FROM res_groups_users_rel rel
                   JOIN ir_model_data data ON data.res_id=rel.gid AND data.model='res.groups'
                   WHERE data.module IN ('base','purchase','stock','maintenance','step_mining_logistics')
                   ORDER BY rel.uid,data.module,data.name""",
        "attachments": (
            "SELECT id,res_model,res_id,name,store_fname,checksum FROM ir_attachment "
            f"WHERE res_model IN ({DOCUMENT_MODELS}) ORDER BY id"
        ),
    }
    for key, sql in extras.items():
        tables[key] = hashlib.sha256(query(database, sql).encode()).hexdigest()
    stored = query(database,
        "SELECT DISTINCT store_fname,checksum FROM ir_attachment WHERE store_fname IS NOT NULL "
        f"AND res_model IN ({DOCUMENT_MODELS}) ORDER BY store_fname,checksum")
    for line in stored.splitlines():
        name, checksum = line.split("|")
        assert re.fullmatch(r"[0-9a-f]{2}/[0-9a-f]{40}", name)
        assert hashlib.sha1((filestore / name).read_bytes()).hexdigest() == checksum
    return tables


def same(expected, actual):
    changed = [key for key, value in expected.items() if actual[key] != value]
    assert not changed, f"Cambiaron registros o relaciones: {changed}"


def installed(database):
    return dict(json.loads(query(database,
        "SELECT json_object_agg(name,json_build_array(latest_version,license)) "
        "FROM ir_module_module WHERE state='installed'")))


def dump(database, path):
    with path.open("xb") as stream:
        pg("pg_dump", "-Fc", database, stdout=stream)
    with path.open("rb") as stream:
        run(PG / "pg_restore", "-f", "/dev/null", stdin=stream)


def config(path, directory, database, port, addons):
    settings = configparser.ConfigParser(interpolation=None)
    settings.read(LIVE_CONFIG)
    settings["options"].update(
        addons_path=addons, data_dir=str(directory), db_name=database,
        dbfilter=f"^{database}$", http_port=str(port),
    )
    with path.open("x", encoding="utf-8") as stream:
        settings.write(stream)
    shutil.chown(path, ODOO_USER, 0)


def command(runtime, cfg):
    return ["/usr/bin/python3.10", str(runtime / "odoo-bin"), "-c", str(cfg)]


def isolated(runtime, cfg, name, log, *args, payload=None):
    python, bin_path, *options = command(runtime, cfg)
    odoo = [python, bin_path, "shell", *options, *args[1:]] if args[0] == "shell" else [
        python, bin_path, *options, *args,
    ]
    with log.open("xb") as output:
        run("systemd-run", "--quiet", "--wait", "--pipe", "--collect", "--unit", name,
            "--uid", ODOO_USER, "--property", "IPAddressDeny=any",
            "--property", "IPAddressAllow=localhost", *odoo,
            input=payload, text=True, stdout=output, stderr=output)


def remove_enterprise(stage, cfg, database):
    payload = f"""
assert env.cr.dbname == {database!r}
assert env.ref('base.main_company').name == 'Prototipo minero T288'
mods = env['ir.module.module'].search([('state','=','installed'),('license','=','OEEL-1')])
assert 'web_enterprise' in mods.mapped('name')
planned = mods | mods.downstream_dependencies()
assert not planned.filtered(lambda m: m.license != 'OEEL-1'), sorted(planned.mapped('name'))
mods.button_immediate_uninstall()
"""
    isolated(ENTERPRISE, cfg, f"t288-uninstall-{database.lower()}", stage / "uninstall.log",
             "shell", "-d", database, "--no-http", payload=payload)


def test_flow(stage, cfg, database):
    stock_views = COMMUNITY / "addons/stock/views/stock_picking_views.xml"
    stock_modes = {}
    for definition in ElementTree.parse(stock_views).iter("record"):
        view_mode = definition.find("field[@name='view_mode']")
        if definition.get("model") == "ir.actions.act_window":
            stock_modes[f"stock.{definition.get('id')}"] = view_mode.text if view_mode is not None else None
    payload = (HERE / "mining_logistics_sample.py").read_text(encoding="utf-8") + f"""
assert env.cr.dbname == {database!r}
assert not env['ir.module.module'].search_count([('state','=','installed'),('license','=','OEEL-1')])
assert not env['ir.cron'].search_count([('active','=',True)])
assert not env['ir.mail_server'].search_count([('active','=',True)])
# The Enterprise add-on amended the existing stock actions in place.
# Restore the modes from the pinned Community XML for those same actions.
restored = []
actions_model = env['ir.actions.act_window']
default_mode = actions_model.default_get(['view_mode'])['view_mode']
for xmlid, view_mode in {stock_modes!r}.items():
    action = env.ref(xmlid, raise_if_not_found=False)
    if action and 'map' in action.view_mode.split(','):
        action.view_mode = view_mode or default_mode
        restored.append(xmlid)
leftover = actions_model.search([('view_mode','ilike','map')])
assert not leftover, leftover.get_external_id()
env.cr.commit()
print('T288_NATIVE_STOCK_VIEWS', sorted(restored))
reviewer = env['res.users'].browse(6).exists()
company = env.ref('base.main_company')
assert reviewer.company_ids == company and not reviewer.has_group('base.group_system')
business = env(user=reviewer,su=False,context=dict(env.context,allowed_company_ids=company.ids,
    tracking_disable=True,mail_create_nosubscribe=True,mail_notify_force_send=False))
view = business['step.mining.workspace'].load_overview()
assert len(view['metrics']) == 5 and len(view['demo']) == 4
product = business['product.product'].search([('default_code','=','000-T288-01')])
purchase = business['purchase.order'].create({{
    'partner_id': env.ref('steps_mining_demo.purchase').partner_id.id,
    'order_line': [(0,0,{{'product_id':product.id,'product_qty':4,'price_unit':100}})],
}})
purchase.button_confirm()
complete(purchase.picking_ids, 4)
dispatch = business['stock.picking.type'].search([('mining_maintenance_dispatch','=',True)])
issue = transfer(business['stock.picking'], dispatch, product, 1)
issue.mining_maintenance_request_id = env.ref('steps_mining_demo.request')
complete(issue, 1)
assert issue.state == 'done' and issue in issue.mining_maintenance_request_id.mining_dispatch_ids
env.cr.rollback()
print('T288_COMMUNITY_FLOW_OK')
"""
    isolated(COMMUNITY, cfg, f"t288-flow-{database.lower()}", stage / "flow.log",
             "shell", "-d", database, "--no-http", "--log-level=error", payload=payload)
    assert "T288_COMMUNITY_FLOW_OK" in (stage / "flow.log").read_text()


def certify(stage, commit, database, qa_unit):
    assert not DROPIN.exists() and (COMMUNITY / "odoo-bin").is_file()
    assert run("git", "-C", COMMUNITY, "remote", "get-url", "origin", capture_output=True,
               text=True).stdout.strip() == "https://github.com/odoo/odoo.git"
    assert run("git", "-C", COMMUNITY, "rev-parse", "HEAD", capture_output=True, text=True).stdout.strip() == PIN
    assert not run("git", "-C", COMMUNITY, "status", "--porcelain", "--untracked-files=no",
                   capture_output=True).stdout
    original = installed(LIVE)
    assert original[MODULE][0] == OLD and "web_enterprise" in original
    stage.mkdir()
    stage.chmod(0o711)
    addon = stage / "addons" / MODULE
    shutil.copytree(HERE.parents[1] / MODULE, addon, ignore=shutil.ignore_patterns("__pycache__"))
    addon.parent.chmod(0o755)
    for path in (addon, *addon.rglob("*")):
        path.chmod(0o755 if path.is_dir() else 0o644)
    license_roots = (COMMUNITY / "addons", COMMUNITY / "odoo/addons", addon.parent)
    expected = {name: spec for name, spec in original.items() if spec[1] != "OEEL-1"}
    assert all(any((root / name / "__manifest__.py").is_file() for root in license_roots) for name in expected)
    assert not any((root / "web_enterprise").exists() for root in license_roots)
    live_files = ROOT / "publish/filestore" / LIVE
    before = fingerprint(LIVE, live_files)
    backup = stage / "enterprise-source.dump"
    dump(LIVE, backup)
    pg("createdb", "-O", ODOO_USER, database)
    with backup.open("rb") as source:
        pg("pg_restore", "--exit-on-error", "-d", database, stdin=source)
    directory = stage / "data"
    directory.mkdir()
    directory.chmod(0o711)
    runtime = directory / "community"
    runtime.mkdir()
    runtime.chmod(0o700)
    shutil.chown(runtime, ODOO_USER, 0)
    files = runtime / "filestore" / database
    shutil.copytree(live_files, files)
    run("chown", "-R", f"{ODOO_USER}:{ODOO_USER}", runtime)
    same(before, fingerprint(database, files))
    ee_config = runtime / "enterprise-source.conf"
    original_config = configparser.ConfigParser(interpolation=None)
    original_config.read(LIVE_CONFIG)
    config(ee_config, runtime, database, QA_PORT, original_config["options"]["addons_path"])
    remove_enterprise(stage, ee_config, database)
    ee_config.unlink()
    same(before, fingerprint(database, files))
    ce_addons = f"{addon.parent},{COMMUNITY / 'addons'}"
    ce_config = runtime / "qa.conf"
    config(ce_config, runtime, database, QA_PORT, ce_addons)
    isolated(COMMUNITY, ce_config, f"t288-upgrade-{database.lower()}", stage / "upgrade.log",
             "-d", database, "--no-http", "--stop-after-init", "--without-demo=all", "-u", MODULE)
    after = installed(database)
    assert set(after) == set(expected) and after[MODULE][0] == NEW
    assert all(after[name] == spec for name, spec in expected.items() if name != MODULE), "Cambió otra versión instalada"
    same(before, fingerprint(database, files))
    test_flow(stage, ce_config, database)
    same(before, fingerprint(database, files))
    run("systemd-run", "--unit", qa_unit, "--uid", ODOO_USER, "--property", "IPAddressDeny=any",
        "--property", "IPAddressAllow=localhost", *command(COMMUNITY, ce_config))
    wait_for_login(QA_PORT)
    (stage / "certificate.json").write_text(json.dumps({
        "commit": commit, "addon": source_hash(addon), "old_config": hashlib.sha256(LIVE_CONFIG.read_bytes()).hexdigest(),
        "runtime": PIN, "providers": sorted(after), "removed": sorted(set(original) - set(after)), "state": before,
    }))
    print("T288_COMMUNITY_COPY_READY", stage, len(after), len(set(original) - set(after)), flush=True)


def rename_databases(first, first_target, second, second_target):
    for name in (first, first_target, second, second_target):
        assert re.fullmatch(r"[A-Z0-9_]+", name)
    query("postgres", f'BEGIN; ALTER DATABASE "{first}" RENAME TO "{first_target}"; '
          f'ALTER DATABASE "{second}" RENAME TO "{second_target}"; COMMIT;')


def publish(stage, commit, database, qa_unit):
    certificate = json.loads((stage / "certificate.json").read_text())
    browser = json.loads((stage / "browser.json").read_text())
    assert certificate["commit"] == commit == browser["commit"] and browser["database"] == database
    assert browser["passed"] and browser["enterprise"] is False
    expected = certificate["state"]
    live_files = ROOT / "publish/filestore" / LIVE
    assert not DROPIN.exists()
    assert installed(LIVE)[MODULE][0] == OLD and installed(database)[MODULE][0] == NEW
    assert source_hash(stage / "addons" / MODULE) == certificate["addon"]
    assert hashlib.sha256(LIVE_CONFIG.read_bytes()).hexdigest() == certificate["old_config"]
    assert not any(row[1] == "OEEL-1" for row in installed(database).values())
    runtime = stage / "data/community"
    candidate_files = runtime / "filestore" / database
    same(expected, fingerprint(LIVE, live_files))
    same(expected, fingerprint(database, candidate_files))

    archive = f"MINERIA_T288_EE_{commit[:12].upper()}"
    delivery = stage / datetime.now(timezone.utc).strftime("publish-%Y%m%dT%H%M%SZ")
    delivery.mkdir()
    config_before = delivery / "odoo.before.conf"
    shutil.copy2(LIVE_CONFIG, config_before)
    shutil.chown(config_before, ODOO_USER, 0)
    target_config = runtime / "live.conf"
    config(target_config, runtime, LIVE, 8108, f"{stage / 'addons'},{COMMUNITY / 'addons'}")
    run("systemctl", "stop", SERVICE, qa_unit)
    moved_database = moved_files = False
    try:
        same(expected, fingerprint(LIVE, live_files))
        same(expected, fingerprint(database, candidate_files))
        dump(LIVE, delivery / "enterprise.before.dump")
        shutil.copytree(live_files, delivery / "enterprise.filestore")
        rename_databases(LIVE, archive, database, LIVE)
        moved_database = True
        candidate_files.rename(candidate_files.with_name(LIVE))
        moved_files = True
        os.replace(target_config, LIVE_CONFIG)
        DROPIN.parent.mkdir(exist_ok=True)
        with DROPIN.open("x") as stream:
            stream.write(f"[Service]\nExecStart=\nExecStart={' '.join(command(COMMUNITY, LIVE_CONFIG))}\n")
        run("systemctl", "daemon-reload")
        run("systemctl", "start", SERVICE)
        wait_for_login(8108)
        assert sorted(installed(LIVE)) == certificate["providers"]
        same(expected, fingerprint(LIVE, candidate_files.with_name(LIVE)))
    except Exception:
        run("systemctl", "stop", SERVICE)
        DROPIN.unlink(missing_ok=True)
        if moved_files:
            candidate_files.with_name(LIVE).rename(candidate_files)
        if moved_database:
            rename_databases(LIVE, database, archive, LIVE)
        os.replace(config_before, LIVE_CONFIG)
        run("systemctl", "daemon-reload")
        run("systemctl", "start", SERVICE)
        raise
    (delivery / "verified.json").write_text(json.dumps({
        "commit": commit, "database": LIVE, "archive": archive, "runtime": PIN,
        "enterprise": 0, "operational_identity": True, "version": NEW,
    }))
    print("T288_COMMUNITY_PUBLISHED", delivery, flush=True)


def main():
    mode, commit = sys.argv[1:]
    assert os.geteuid() == 0 and os.uname().nodename == "odoo-new"
    assert mode in ("certify", "publish") and re.fullmatch("[0-9a-f]{40}", commit)
    suffix = commit[:12]
    stage = ROOT / f"community-{suffix}"
    database = f"MINERIA_T288_CE_{suffix.upper()}"
    qa_unit = f"odoo18-mineria-community-{suffix}"
    os.umask(0o077)
    with open(LOCK, "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if mode == "certify":
            certify(stage, commit, database, qa_unit)
        else:
            publish(stage, commit, database, qa_unit)


if __name__ == "__main__":
    main()
