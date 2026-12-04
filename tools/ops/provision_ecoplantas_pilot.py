"""Build and publish the isolated T281 EcoPlantas evaluation environment."""
import argparse
import ast
import configparser
import fcntl
import json
import os
from pathlib import Path
import pwd
import re
import secrets
import shutil
import socket
import subprocess
import time
from urllib.request import Request, urlopen

from move_ecoplantas_to_development import (
    REPO, config, dump, file_hash, modules, odoo, package_hash, query, run, write_config,
)
from provision_ecoplantas_demo import ROOT as HISTORICAL, private_json
from test_nursery_development import run_pilot

ROOT = Path("/opt/steps-demos/ecoplantas-piloto")
APP = "odoo18-ecoplantas-piloto"
ROLE = "ecoplantas_pilot"
DB = "ECOPLANTAS_PILOTO"
QA = "ECOPLANTAS_DEV_QA_t281"
DOMAIN = "ecoplantas-piloto.stepsapp.cl"
PORT = 8085
ACME_CONFIG = Path("/etc/letsencrypt-ecoplantas-piloto")
ACME_WORK = Path("/var/lib/letsencrypt-ecoplantas-piloto")
ACME_LOGS = Path("/var/log/letsencrypt-ecoplantas-piloto")
NATIVE = ("web_enterprise", "crm", "sale_management", "purchase_stock", "stock_account",
          "account_accountant", "l10n_cl", "mrp_mps", "sale_margin")
CUSTOM = ("step_costing_driver", "step_agriculture_core", "step_agriculture_catalogs",
          "step_ecoplantas_greenhouse", "step_nursery_shared_costs", "step_nursery_operations")
BIN = ROOT / "runtime/odoo-bin"
MARKER = "# BEGIN STEPS ECOPLANTAS T281\n"


def db_exists(name):
    return query("postgres", f"SELECT 1 FROM pg_database WHERE datname='{name}'") == "1"


def app_config(db):
    return ROOT / (db + ".conf")


def cmd(db, tag, code=None, args=()):
    return odoo(app_config(db), db, ROLE, BIN, ROOT / f"{db}-{tag}.log", code, args=args)


def initial_config(db):
    cfg = configparser.ConfigParser(interpolation=None)
    cfg["options"] = {
        "admin_passwd": secrets.token_urlsafe(48), "db_name": db, "dbfilter": f"^{db}$",
        "db_user": ROLE, "db_host": "/var/run/postgresql", "db_port": "5432",
        "list_db": "False", "addons_path": f"{ROOT}/release,{ROOT}/native-addons",
        "data_dir": str(ROOT / (db + "-data")), "http_interface": "127.0.0.1",
        "http_port": str(PORT), "workers": "0", "max_cron_threads": "0", "db_maxconn": "12",
        "proxy_mode": "True", "smtp_server": "invalid", "smtp_port": "1025",
    }
    path = app_config(db)
    write_config(cfg, path)
    path.chmod(0o640)
    os.chown(path, 0, pwd.getpwnam(ROLE).pw_gid)


def restrict_role():
    hba = Path(query("postgres", "SHOW hba_file"))
    original = hba.read_bytes()
    assert MARKER.encode() not in original
    backup = ROOT / "pg_hba-before.conf"
    backup.write_bytes(original)
    backup.chmod(0o600)
    rules = (MARKER + f'local "{DB}","{QA}",postgres {ROLE} peer\n'
             + f"local all {ROLE} reject\nhost all {ROLE} 0.0.0.0/0 reject\n"
             + f"host all {ROLE} ::/0 reject\n# END STEPS ECOPLANTAS T281\n")
    hba.write_bytes(rules.encode() + original)
    try:
        assert query("postgres", "SELECT count(*) FROM pg_hba_file_rules WHERE error IS NOT NULL") == "0"
        assert query("postgres", "SELECT pg_reload_conf()") == "t"
        run("sudo", "-u", ROLE, "psql", "-XAt", "-d", "postgres", "-c", "SELECT 1",
            stdout=subprocess.DEVNULL)
        for db in ("LAB_TAREAS", "ECOPLANTAS", "CERRO_EL_PLOMO"):
            access = subprocess.run(["sudo", "-u", ROLE, "psql", "-XAt", "-d", db, "-c", "SELECT 1"],
                                    capture_output=True, text=True)
            assert access.returncode and "pg_hba.conf" in access.stderr, db
    except Exception:
        hba.write_bytes(original)
        query("postgres", "SELECT pg_reload_conf()")
        raise


def complete_native_dependencies(native_root, custom_root):
    roots = [Path(entry.strip()) for entry in config("/etc/dev_odoo18.conf")["options"]["addons_path"].split(",")]
    visited = set()

    def include(name):
        if name in visited:
            return
        visited.add(name)
        if name in CUSTOM:
            directory = custom_root / name
        else:
            assert not name.startswith(("step_", "studio_", "l10n_cl_simpledigital")), name
            directory = native_root / name
            if not directory.is_dir():
                source = next((root / name for root in roots if (root / name / "__manifest__.py").is_file()), None)
                assert source, f"Missing native dependency {name}"
                code = (source / "__manifest__.py").read_text(encoding="utf-8")
                manifest = ast.literal_eval(code)
                assert ("Part of Odoo" in code or "Odoo" in manifest.get("author", "")), name
                shutil.copytree(source, directory, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".git"))
        manifest = ast.literal_eval((directory / "__manifest__.py").read_text(encoding="utf-8"))
        for dependency in manifest.get("depends", []):
            include(dependency)

    for name in (*NATIVE, *CUSTOM):
        include(name)

def package(source, commit, payload):
    assert not ROOT.exists() and not db_exists(QA) and not db_exists(DB)
    assert not query("postgres", f"SELECT 1 FROM pg_roles WHERE rolname='{ROLE}'")
    assert shutil.disk_usage("/opt").free > 8 * 2**30
    assert (HISTORICAL / "published.json").exists()
    assert str(source).startswith("/opt/") or str(source).startswith("/tmp/")
    expected = {name: ast.literal_eval((source / name / "__manifest__.py").read_text())["version"] for name in CUSTOM}
    installed = modules("LAB_TAREAS")
    assert all(installed.get(name) == expected[name] for name in CUSTOM if name not in (
        "step_agriculture_core", "step_agriculture_catalogs")), expected
    current_keys = query("LAB_TAREAS", """
        SELECT name FROM ir_model_data WHERE module='steps_nursery_pilot' ORDER BY name
    """).splitlines()
    assert {"plan_MRP10000", "plan_MRP50000"} <= set(current_keys)
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", PORT))
    run("useradd", "--system", "--user-group", "--home-dir", str(ROOT), "--no-create-home",
        "--shell", "/usr/sbin/nologin", ROLE)
    uid = pwd.getpwnam(ROLE)
    ROOT.mkdir(mode=0o750)
    os.chown(ROOT, 0, uid.pw_gid)
    for src, target in ((HISTORICAL / "runtime", ROOT / "runtime"),
                        (HISTORICAL / "addons", ROOT / "native-addons")):
        shutil.copytree(src, target, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".git"))
    release = ROOT / "release"
    release.mkdir()
    for name in CUSTOM:
        shutil.copytree(source / name, release / name)
    complete_native_dependencies(ROOT / "native-addons", release)
    for path in (ROOT / "runtime", ROOT / "native-addons", release):
        for entry in (path, *path.rglob("*")):
            os.chown(entry, 0, uid.pw_gid)
            entry.chmod(0o750 if entry.is_dir() or entry.stat().st_mode & 0o100 else 0o640)
    run("sudo", "-u", "postgres", "createuser", "--no-superuser", "--no-createdb", "--no-createrole", ROLE)
    restrict_role()
    for db in (QA, DB):
        data = ROOT / (db + "-data")
        data.mkdir(mode=0o700)
        os.chown(data, uid.pw_uid, uid.pw_gid)
        initial_config(db)
    private_json(ROOT / "package.json", {"commit": commit, "keys": current_keys, "versions": expected,
                 "modules": {name: package_hash(release / name) for name in CUSTOM},
                 "payload": file_hash(payload)})
    print("T281_PACKAGE_READY", flush=True)


def prepare_account(db):
    account = json.loads(query("LAB_TAREAS", """
        SELECT json_build_object('login',u.login,'name',p.name,'password',u.password)
        FROM res_users u JOIN res_partner p ON p.id=u.partner_id WHERE u.id=2 AND u.active
    """))
    assert account["password"] and account["login"]
    script = f"""
from odoo import Command
company = env.ref('base.main_company')
company.write({{'name':'EcoPlantas','country_id':env.ref('base.cl').id,'currency_id':env.ref('base.CLP').id}})
env.ref('base.CLP').active = True
admin = env.ref('base.user_admin')
profile = {account!r}
admin.with_context(no_reset_password=True, tracking_disable=True, mail_notrack=True, mail_notify_force_send=False).write(
    {{'login':profile['login'],'name':profile['name'],'lang':'es_CL','tz':'America/Santiago'}})
env.cr.execute('UPDATE res_users SET password=%s WHERE id=%s', [profile['password'], admin.id])
env.cr.commit()
"""
    cmd(db, "profile", script)


SETUP = f"""
from odoo import Command
company = env.ref('base.main_company')
assert company.name == 'EcoPlantas'
if company.chart_template != 'cl':
    env['account.chart.template'].try_loading('cl', company, install_demo=False)
assert company.chart_template == 'cl'
if not company.external_report_layout_id:
    company.external_report_layout_id = env.ref('web.external_layout_standard')
env.ref('base.user_root').groups_id = [Command.link(env.ref('account.group_account_user').id)]
admin = env.ref('base.user_admin')
admin.write({{'groups_id':[Command.link(env.ref(group).id) for group in (
    'step_ecoplantas_greenhouse.group_greenhouse', 'account.group_account_manager', 'account.group_account_user',
    'mrp.group_mrp_manager','purchase.group_purchase_manager','stock.group_stock_manager',
    'sales_team.group_sale_manager','quality.group_quality_manager','maintenance.group_equipment_manager',
    'analytic.group_analytic_accounting')]}})
if not env['account.analytic.account'].search_count([('company_id','=',company.id)]):
    plan = env['account.analytic.plan'].search([('parent_id','=',False)],limit=1)
    plan = plan or env['account.analytic.plan'].create({{'name':'Centros de costos EcoPlantas'}})
    env['account.analytic.account'].create({{'name':'EcoPlantas','company_id':company.id,'plan_id':plan.id}})
env['ir.cron'].search([('active','=',True)]).active = False
env['ir.mail_server'].search([('active','=',True)]).active = False
if 'fetchmail.server' in env:
    env['fetchmail.server'].search([('active','=',True)]).active = False
params = env['ir.config_parameter']
params.set_param('web.base.url','https://{DOMAIN}')
params.set_param('web.base.url.freeze','True')
params.set_param('steps.ecoplantas.mode','demo')
env.cr.commit()
"""


def proof(db, payload, exercise=False):
    spec = run_pilot(app_config(db), db, ROLE, ROOT, payload, exercise=exercise, binary=BIN)
    if db == QA:
        # The fresh admin profile can queue native security alerts before the demo has SMTP.
        assert not query(QA, "SELECT id FROM mail_mail WHERE state='sent' LIMIT 1")
        query(QA, "UPDATE mail_mail SET state='cancel' WHERE state IN ('outgoing','exception')")
    keys = query(db, "SELECT name FROM ir_model_data WHERE module='steps_nursery_pilot' ORDER BY name").splitlines()
    identity = lambda name: query(name, "SELECT value FROM ir_config_parameter WHERE key='database.uuid'")
    assert identity(db) and identity(db) != identity("LAB_TAREAS") and identity(db) != identity("ECOPLANTAS")
    assert query(db, "SELECT count(*) FROM res_company") == "1"
    assert not query(db, "SELECT id FROM sale_order WHERE state NOT IN ('draft','cancel') LIMIT 1")
    assert not query(db, "SELECT id FROM purchase_order WHERE state NOT IN ('draft','cancel') LIMIT 1")
    assert not query(db, "SELECT id FROM account_move WHERE state='posted' LIMIT 1")
    assert not query(db, "SELECT id FROM ir_cron WHERE active UNION ALL SELECT id FROM ir_mail_server WHERE active")
    assert not query(db, "SELECT id FROM mail_mail WHERE state IN ('outgoing','sent','exception') LIMIT 1")
    return spec, keys


def backup(db):
    path = ROOT / "certified-demo.dump"
    dump(db, path)
    run("pg_restore", "--exit-on-error", "--file=/dev/null", path)
    source = ROOT / (db + "-data") / "filestore" / db
    if source.exists():
        shutil.copytree(source, ROOT / "certified-filestore")
    return path


def configure_qa_fixtures():
    """Expose upstream test imports only in the private certification registry."""
    target = ROOT / "qa-test-addons"
    target.mkdir(exist_ok=True)
    uid = pwd.getpwnam(ROLE)
    os.chown(target, 0, uid.pw_gid)
    target.chmod(0o750)
    for source_root in (Path("/opt/odoo18/odoo/addons"), Path("/opt/odoo18/addons")):
        for source in source_root.glob("test_*"):
            if not (source / "__manifest__.py").is_file():
                continue
            destination = target / source.name
            if not destination.exists():
                shutil.copytree(source, destination, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".git"))
                for entry in (destination, *destination.rglob("*")):
                    os.chown(entry, 0, uid.pw_gid)
                    entry.chmod(0o750 if entry.is_dir() else 0o640)
    assert (target / "test_mimetypes").is_dir()
    path = app_config(QA)
    options = config(path)
    native = options["options"]["addons_path"].split(",")
    if str(target) not in native:
        options["options"]["addons_path"] = ",".join([*native, str(target)])
        write_config(options, path)
        os.chown(path, 0, uid.pw_gid)
        path.chmod(0o640)


def current_pilot_input(payload, manifest, *, align_private_copy):
    """Carry the replenishment configuration currently present in Development."""
    spec = json.loads(payload.read_text(encoding="utf-8-sig"))
    expected = set(manifest["keys"])
    selected = [key for key in ("seed_lettuce", "substrate", "starter") if f"reorder_{key}" in expected]
    spec["reorder_keys"] = selected
    if align_private_copy:
        script = f"""
for key in {sorted({"seed_lettuce", "substrate", "starter"} - set(selected))!r}:
    point = env.ref('steps_nursery_pilot.reorder_' + key, raise_if_not_found=False)
    if point:
        assert env.cr.dbname == {QA!r} and point._name == 'stock.warehouse.orderpoint'
        assert point.company_id == env.ref('base.main_company') and point.product_id.default_code.startswith('PILV-')
        point.unlink()
env.cr.commit()
"""
        cmd(QA, "current-replenishment", script)
    effective = ROOT / "current-pilot.json"
    private_json(effective, spec)
    return effective


def certify(payload):
    manifest = json.loads((ROOT / "package.json").read_text())
    assert manifest["payload"] == file_hash(payload)
    if not db_exists(QA):
        run("sudo", "-u", "postgres", "createdb", "-O", ROLE, QA)
    query(QA, "CREATE EXTENSION IF NOT EXISTS pg_trgm; CREATE EXTENSION IF NOT EXISTS unaccent;")
    configure_qa_fixtures()
    table = query(QA, "SELECT to_regclass('public.ir_module_module')")
    if not table or modules(QA).get("base") is None:
        cmd(QA, "base", args=("-i", "base", "--load-language=es_CL", "--stop-after-init"))
    prepare_account(QA)
    installed = modules(QA)
    missing = [name for name in (*NATIVE, *CUSTOM) if name not in installed]
    if missing:
        cmd(QA, "install", args=("-i", ",".join(missing), "--stop-after-init"))
    cmd(QA, "setup", SETUP)
    cmd(QA, "modules", args=("--test-tags", "/step_nursery_operations", "--stop-after-init"))
    log = (ROOT / f"{QA}-modules.log").read_text()
    count = int(re.search(r"0 failed, 0 error\(s\) of ([1-9][0-9]*)", log).group(1))
    assert count >= 14
    effective = current_pilot_input(payload, manifest, align_private_copy=True)
    result, keys = proof(QA, effective, exercise=True)
    assert keys == manifest["keys"] and result["exercise"]["cycle"]["delivered_net"] == 8500
    assert result["exercise"]["MRP50000"]["chamber_batches"] >= 3
    assert {name: modules(QA)[name] for name in CUSTOM} == manifest["versions"]
    image = backup(QA)
    private_json(ROOT / "qa.json", {"commit": manifest["commit"], "dump_sha256": file_hash(image),
                 "tests": count, "views": result["views"], "exercise": result["exercise"],
                 "current_inputs_sha256": file_hash(effective)})
    print("T281_CERTIFIED", count, flush=True)


def publish(payload):
    manifest = json.loads((ROOT / "package.json").read_text())
    qa = json.loads((ROOT / "qa.json").read_text())
    assert qa["commit"] == manifest["commit"] and manifest["payload"] == file_hash(payload)
    assert {name: package_hash(ROOT / "release" / name) for name in CUSTOM} == manifest["modules"]
    image = ROOT / "certified-demo.dump"
    assert qa["dump_sha256"] == file_hash(image)
    assert not db_exists(DB)
    run("sudo", "-u", "postgres", "createdb", "-O", ROLE, DB)
    query(DB, "CREATE EXTENSION IF NOT EXISTS pg_trgm; CREATE EXTENSION IF NOT EXISTS unaccent;")
    with image.open("rb") as stream:
        run("sudo", "-u", "postgres", "pg_restore", "--no-owner", "--no-acl", "--no-comments",
            "--role", ROLE, "--exit-on-error", "-d", DB, stdin=stream)
    uid = pwd.getpwnam(ROLE)
    filestore = ROOT / (DB + "-data") / "filestore" / DB
    if (ROOT / "certified-filestore").exists():
        shutil.copytree(ROOT / "certified-filestore", filestore)
        for entry in (filestore.parent, filestore, *filestore.rglob("*")):
            os.chown(entry, uid.pw_uid, uid.pw_gid)
    cmd(DB, "identity", "env['ir.config_parameter'].init(force=True)\nenv.cr.commit()\n")
    assert {name: modules(DB)[name] for name in CUSTOM} == manifest["versions"]
    effective = current_pilot_input(payload, manifest, align_private_copy=False)
    assert qa["current_inputs_sha256"] == file_hash(effective)
    result, keys = proof(DB, effective)
    assert not result["created"] and keys == manifest["keys"] and result["views"] == qa["views"]
    service = Path("/etc/systemd/system") / (APP + ".service")
    assert not service.exists()
    service.write_text(f"""[Unit]
Description=Odoo EcoPlantas pilot T281
After=postgresql.service
[Service]
Type=simple
User={ROLE}
Group={ROLE}
WorkingDirectory={ROOT}/runtime
ExecStart=/usr/bin/python3.10 {BIN} -c {app_config(DB)}
Restart=on-failure
UMask=0027
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=full
IPAddressDeny=any
IPAddressAllow=localhost
[Install]
WantedBy=multi-user.target
""")
    run("systemctl", "daemon-reload")
    run("systemctl", "enable", "--now", APP)
    for attempt in range(25):
        try:
            with urlopen(f"http://127.0.0.1:{PORT}/web/login", timeout=15) as response:
                assert response.status == 200 and b"password" in response.read()
            break
        except OSError:
            if attempt == 24:
                raise
            time.sleep(2)
    private_json(ROOT / "live.json", {"commit": manifest["commit"], "database": DB, "views": result["views"],
                 "versions": manifest["versions"], "mode": "demo", "loopback": PORT})
    print("T281_DEMO_AVAILABLE_LOCALLY", flush=True)


def verify_http(origin):
    out = cmd(DB, "review-session", """
import json
from odoo import http
company = env.ref('base.main_company')
user = env.ref('base.user_admin')
plan = env.ref('steps_nursery_pilot.plan_MRP10000')
action = env.ref('step_nursery_operations.action_nursery_plan')
menu = env.ref('step_nursery_operations.menu_nursery_plan')
session = http.root.session_store.new()
session.update({'db':env.cr.dbname,'uid':user.id,'login':user.login,
    'context':dict(user.with_user(user).context_get(),allowed_company_ids=company.ids),
    'session_token':user._compute_session_token(session.sid)})
http.root.session_store.save(session)
print('T281_HTTP_PROOF ' + json.dumps({'session':session.sid,'company':company.id,
    'plan':plan.id,'action':action.id,'menu':menu.id}))
env.cr.rollback()
""")
    server_log = ROOT / f"{DB}-review-session.log"
    try:
        data, = [json.loads(line.split(" ", 1)[1]) for line in out.splitlines() if line.startswith("T281_HTTP_PROOF ")]
    finally:
        server_log.unlink(missing_ok=True)
    cookie = {"Cookie": "session_id=" + data["session"]}

    def rpc(path, params):
        message = json.dumps({"jsonrpc": "2.0", "method": "call", "id": 1, "params": params}).encode()
        request = Request(origin + path, data=message, headers=dict(cookie, **{"Content-Type": "application/json"}))
        with urlopen(request, timeout=30) as response:
            result = json.load(response)
        assert "result" in result, result.get("error", {}).get("message", "Odoo request failed")
        return result["result"]

    try:
        info = rpc("/web/session/get_session_info", {})
        assert info["db"] == DB and info["uid"] and len(info["user_companies"]["allowed_companies"]) == 1
        with urlopen(Request(origin + "/web/webclient/load_menus/t281", headers=cookie), timeout=30) as response:
            menus = json.load(response)
        assert menus[str(data["menu"])]["id"] == data["menu"]
        route = f"/odoo/action-{data['action']}?cids={data['company']}"
        with urlopen(Request(origin + route, headers=cookie), timeout=45) as response:
            assert response.status == 200 and "/web/login" not in response.geturl() and b"web.assets" in response.read()
        model = "step.nursery.plan"
        target = "/web/dataset/call_kw/" + model
        api = {"model": model, "kwargs": {"context": {"allowed_company_ids": [data["company"]]}}}
        plan, = rpc(target + "/web_read", dict(api, method="web_read",
                    args=[[data["plan"]], {"tray_count": {}, "sowing_units": {}}]))
        assert (plan["tray_count"], plan["sowing_units"]) == (10000, 2060000)
        form = rpc(target + "/get_view", dict(api, method="get_view", args=[False, "form"]))
        assert "<form" in form["arch"]
        return {"database": DB, "route": route, "tray_count": plan["tray_count"],
                "sowing_units": plan["sowing_units"], "form": True, "menu": True}
    finally:
        cmd(DB, "remove-review-session", f"""
from odoo import http
entry = http.root.session_store.get({data['session']!r})
if entry.get('db') == env.cr.dbname:
    http.root.session_store.delete(entry)
env.cr.rollback()
""")
        (ROOT / f"{DB}-remove-review-session.log").unlink(missing_ok=True)


def enable_certificate_renewal():
    service = APP + "-cert-renew.service"
    timer = APP + "-cert-renew.timer"
    root = Path("/etc/systemd/system")
    marker = "# EcoPlantas T281 dedicated certificate\n"
    definitions = {
        service: marker + f"""[Unit]
Description=Renew the independent EcoPlantas demo certificate
After=network-online.target
[Service]
Type=oneshot
ExecStart={shutil.which('certbot')} renew --quiet --config-dir {ACME_CONFIG} --work-dir {ACME_WORK} --logs-dir {ACME_LOGS} --deploy-hook "/usr/bin/systemctl reload nginx"
""",
        timer: marker + f"""[Unit]
Description=Check the independent EcoPlantas demo certificate daily
[Timer]
OnCalendar=*-*-* 08:40:00
RandomizedDelaySec=25min
Persistent=true
Unit={service}
[Install]
WantedBy=timers.target
""",
    }
    for name, content in definitions.items():
        path = root / name
        assert not path.exists() or path.read_text().startswith(marker), str(path)
        path.write_text(content)
    run("systemctl", "daemon-reload")
    run("systemctl", "enable", "--now", timer)
    run("systemctl", "is-active", "--quiet", timer)


def enable_https():
    live = json.loads((ROOT / "live.json").read_text())
    assert live["database"] == DB and live["mode"] == "demo"
    host_ip = json.loads((Path(__file__).with_name("environments.json")).read_text())["public_ip"]
    answers = {row[4][0] for row in socket.getaddrinfo(DOMAIN, 443, family=socket.AF_INET)}
    assert answers == {host_ip}, f"The demo domain must resolve to the registered host: {DOMAIN}"
    local = verify_http(f"http://127.0.0.1:{PORT}")
    site = Path("/etc/nginx/sites-available") / DOMAIN
    enabled = Path("/etc/nginx/sites-enabled") / DOMAIN
    marker = "# Steps EcoPlantas independent demo T281\n"
    assert not site.exists() or site.read_text().startswith(marker)
    assert not enabled.exists() or enabled.is_symlink() and enabled.resolve() == site
    certificate = ACME_CONFIG / "live" / DOMAIN
    challenge = "location ^~ /.well-known/acme-challenge/ { root /var/www/letsencrypt; try_files $uri =404; }"
    if not (certificate / "fullchain.pem").exists():
        site.write_text(marker + f"""server {{
listen 80; listen [::]:80; server_name {DOMAIN};
{challenge}
location / {{ return 503; }}
}}
""")
        if not enabled.is_symlink():
            enabled.symlink_to(site)
        run("nginx", "-t")
        run("systemctl", "reload", "nginx")
        run("certbot", "certonly", "--non-interactive", "--agree-tos", "--register-unsafely-without-email",
            "--config-dir", ACME_CONFIG, "--work-dir", ACME_WORK, "--logs-dir", ACME_LOGS,
            "--webroot", "-w", "/var/www/letsencrypt", "-d", DOMAIN)
    site.write_text(marker + f"""server {{
listen 80; listen [::]:80; server_name {DOMAIN};
{challenge}
location / {{ return 308 https://{DOMAIN}$request_uri; }}
}}
server {{
listen 443 ssl http2; listen [::]:443 ssl http2; server_name {DOMAIN};
ssl_certificate {certificate}/fullchain.pem;
ssl_certificate_key {certificate}/privkey.pem;
include /etc/letsencrypt/options-ssl-nginx.conf;
ssl_dhparam /etc/letsencrypt/ssl-dhparams.pem;
client_max_body_size 100m;
add_header Strict-Transport-Security "max-age=31536000" always;
location ^~ /web/database {{ return 404; }}
location / {{
proxy_pass http://127.0.0.1:{PORT};
proxy_set_header Host $host;
proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
proxy_set_header X-Forwarded-Proto https;
proxy_read_timeout 180s;
}}
}}
""")
    if not enabled.is_symlink():
        enabled.symlink_to(site)
    run("nginx", "-t")
    run("systemctl", "reload", "nginx")
    for attempt in range(12):
        try:
            https = verify_http("https://" + DOMAIN)
            break
        except OSError:
            if attempt == 11:
                raise
            time.sleep(2)
    assert local == https
    enable_certificate_renewal()
    private_json(ROOT / "https.json", {"url": "https://" + DOMAIN, "proof": https, "commit": live["commit"]})
    print("T281_DEMO_HTTPS_OK", "https://" + DOMAIN + https["route"], flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("package", "certify", "publish", "https"))
    parser.add_argument("payload", type=Path)
    parser.add_argument("--commit")
    args = parser.parse_args()
    assert os.geteuid() == 0 and args.payload.is_file()
    with open("/run/lock/steps-environments.lock", "a") as lease:
        fcntl.flock(lease, fcntl.LOCK_EX)
        if args.action == "package":
            assert args.commit and re.fullmatch("[0-9a-f]{40}", args.commit)
            package(REPO, args.commit, args.payload)
        elif args.action == "certify":
            certify(args.payload)
        elif args.action == 'publish':
            publish(args.payload)
        else:
            enable_https()
