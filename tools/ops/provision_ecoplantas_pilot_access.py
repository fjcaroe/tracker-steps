"""Provision a new internal preparation account on the independent EcoPlantas pilot.

Supply the identity and initial password as JSON on stdin. Existing accounts
are never updated. The permission check runs on a fresh, isolated database
copy before the same account is created in the pilot.
"""
import argparse
import configparser
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
from http.cookiejar import CookieJar
import json
import os
from pathlib import Path
import pwd
import subprocess
import sys
import tempfile
from urllib.request import HTTPCookieProcessor, Request, build_opener


ROOT = Path("/opt/steps-demos/ecoplantas-piloto")
DB = "ECOPLANTAS_PILOTO"
ROLE = "ecoplantas_pilot"
CONFIG = ROOT / f"{DB}.conf"
URL = "https://ecoplantas-piloto.stepsapp.cl"

ACCOUNT = """
from datetime import timedelta
from odoo import Command
import json

company = env.ref('base.main_company')
company_context = dict(env.context, allowed_company_ids=company.ids)
quiet = dict(company_context, no_reset_password=True, tracking_disable=True,
             mail_notrack=True, mail_create_nosubscribe=True,
             mail_notify_force_send=False, mail_auto_subscribe_no_notify=True)
users = env['res.users'].with_context(quiet, active_test=False)
account = users.search([('login', '=ilike', LOGIN)])
assert len(account) == int(VERIFY_EXISTING)
before_users = [(user.id, user.login, user.active) for user in users.search([])]
def deliveries():
    env.cr.execute('SELECT (SELECT count(*) FROM mail_mail), '
                   '(SELECT count(*) FROM mail_notification)')
    return env.cr.fetchone()
before_deliveries = deliveries()
groups = (
    'base.group_user',
    'step_nursery_operations.group_nursery_manager',
    'step_ecoplantas_greenhouse.group_greenhouse',
    'mrp.group_mrp_manager',
    'purchase.group_purchase_manager',
    'stock.group_stock_manager',
    'sales_team.group_sale_salesman_all_leads',
    'account.group_account_user',
    'quality.group_quality_manager',
    'maintenance.group_equipment_manager',
    'analytic.group_analytic_accounting',
)
profile = {
    'name': NAME, 'login': LOGIN, 'email': LOGIN, 'password': PASSWORD,
    'company_id': company.id, 'company_ids': [Command.set(company.ids)],
    'groups_id': [Command.set([env.ref(group).id for group in groups])],
    'lang': 'es_CL', 'tz': 'America/Santiago',
    'action_id': env.ref('step_nursery_operations.action_nursery_plan').id,
}
if not VERIFY_EXISTING:
    account = users.create(profile)
assert all(account.has_group(group) for group in groups)
assert account.company_ids == company and account.company_id == company
assert not account.share and not account.has_group('base.group_system')
assert not account.has_group('base.group_erp_manager')
assert account.with_user(account)._check_credentials(
    {'type': 'password', 'password': PASSWORD}, {'interactive': True})['uid'] == account.id
business = env(user=account, su=False, context=company_context)
menu = env.ref('step_nursery_operations.menu_nursery_plan')
assert menu.id in business['ir.ui.menu']._visible_menu_ids()
plan = env.ref('steps_nursery_pilot.plan_MRP10000').with_env(business)
view = env.ref('step_nursery_operations.view_nursery_plan_form')
assert plan.get_views([(view.id, 'form')])['views']['form']['arch']
assert plan.tray_count == 10000 and plan.cycle_id and plan.sale_line_id
versions = {module.name: module.latest_version for module in env['ir.module.module'].search([('name', 'in', ['step_nursery_operations', 'step_ecoplantas_greenhouse', 'step_nursery_shared_costs']), ('state', '=', 'installed')])}
assert len(versions) == 3 and deliveries() == before_deliveries
if EXERCISE:
    original = plan.sowing_at
    plan.write({'promised_at': plan.promised_at + timedelta(days=1)})
    assert plan.sowing_at == original + timedelta(days=1)
    env.cr.rollback()
elif VERIFY_EXISTING:
    env.cr.rollback()
else:
    assert [(user.id, user.login, user.active) for user in users.search([('id', '!=', account.id)])] == before_users
    assert deliveries() == before_deliveries
    env.cr.commit()
    env.registry.signal_changes()
print('ACCESS_PROOF ' + json.dumps({
    'uid': account.id, 'menu': menu.id, 'view': view.id, 'plan': plan.id,
    'action': menu.action.id, 'company': company.id, 'exercise': EXERCISE, 'versions': versions,
}))
"""


def odoo(config, identity, exercise, verify_existing):
    header = "\n".join(f"{key} = {value!r}" for key, value in identity.items())
    command = ["sudo", "-n", "-u", ROLE, "/usr/bin/python3.10", str(ROOT / "runtime/odoo-bin"),
               "shell", "-c", str(config), "-d", DB, "--no-http", "--workers=0",
               "--max-cron-threads=0", "--log-level=error"]
    result = subprocess.run(command, input=header + f"\nEXERCISE = {exercise!r}\nVERIFY_EXISTING = {verify_existing!r}\n" + ACCOUNT,
                            text=True, capture_output=True, cwd="/tmp")
    proof = [line for line in result.stdout.splitlines() if line.startswith("ACCESS_PROOF ")]
    if result.returncode or len(proof) != 1:
        # Show only the failing source line number. Tracebacks can contain credential values.
        frames = [line.strip() for line in result.stderr.splitlines()
                  if 'File "<string>", line' in line]
        raise RuntimeError(f"Odoo access check failed: exercise={exercise}, frame={frames[-1:]}")
    return json.loads(proof[0].removeprefix("ACCESS_PROOF "))


@contextmanager
def isolated_pilot_copy(backup):
    account = pwd.getpwnam(ROLE)
    pg_bin = Path(subprocess.check_output(["pg_config", "--bindir"], text=True).strip())

    with tempfile.TemporaryDirectory(prefix="t281-pg-", dir="/tmp") as work:
        directory = Path(work)
        os.chown(directory, account.pw_uid, account.pw_gid)
        data = directory / "data"

        def pg(tool, *args, **kwargs):
            subprocess.run(["sudo", "-n", "-u", ROLE, str(pg_bin / tool), *map(str, args)],
                           check=True, **kwargs)

        pg("initdb", "-D", data, "--no-locale", "--encoding=UTF8", "--auth-local=peer",
           "--auth-host=reject", stdout=subprocess.DEVNULL)
        pg("pg_ctl", "-D", data, "-o", f"-k {directory} -c listen_addresses=''",
           "-l", directory / "postgres.log", "-w", "start", stdout=subprocess.DEVNULL)
        try:
            pg("createdb", "-h", directory, DB)
            with backup.open("rb") as stream:
                pg("pg_restore", "-h", directory, "-d", DB, "--exit-on-error",
                   "--no-owner", "--no-acl", stdin=stream)
            config = configparser.ConfigParser(interpolation=None)
            config.read(CONFIG)
            config["options"].update(db_host=str(directory), data_dir=str(directory / "odoo"),
                                     smtp_server="invalid", smtp_port="1025")
            private_config = directory / "odoo.conf"
            with private_config.open("w", encoding="utf-8") as stream:
                config.write(stream)
            private_config.chmod(0o640)
            os.chown(private_config, 0, account.pw_gid)
            yield private_config
        finally:
            pg("pg_ctl", "-D", data, "-w", "-m", "fast", "stop", stdout=subprocess.DEVNULL)


def certify(backup, identity, verify_existing):
    with isolated_pilot_copy(backup) as config:
        return odoo(config, identity, exercise=True, verify_existing=verify_existing)


def verify_https(identity, proof):
    client = build_opener(HTTPCookieProcessor(CookieJar()))

    def rpc(route, params):
        request = Request(URL + route, data=json.dumps({
            "jsonrpc": "2.0", "method": "call", "id": 1, "params": params,
        }).encode(), headers={"Content-Type": "application/json"})
        with client.open(request, timeout=30) as response:
            data = json.load(response)
        if "error" in data:
            raise RuntimeError(f"Odoo HTTPS verification failed at {route}")
        return data.get("result")

    session = rpc("/web/session/authenticate", {
        "db": DB, "login": identity["LOGIN"], "password": identity["PASSWORD"],
    })
    assert session["uid"] == proof["uid"] and session["db"] == DB
    assert set(session["user_companies"]["allowed_companies"]) == {str(proof["company"])}
    try:
        with client.open(URL + "/web/webclient/load_menus/t281-preparation-access", timeout=30) as response:
            menus = json.load(response)
        assert menus[str(proof["menu"])]["actionID"] == proof["action"]
        route = "/web/dataset/call_kw"
        model = "step.nursery.plan"
        views = rpc(route, {"model": model, "method": "get_views",
                            "args": [[[proof["view"], "form"]]], "kwargs": {}})
        assert views["views"]["form"]["arch"]
        rows = rpc(route, {"model": model, "method": "read", "args": [[proof["plan"]],
                    ["tray_count", "sale_line_id", "cycle_id"]], "kwargs": {}})
        assert rows[0]["tray_count"] == 10000 and rows[0]["sale_line_id"] and rows[0]["cycle_id"]
    finally:
        rpc("/web/session/destroy", {})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--verify-existing', action='store_true',
                        help='Retest the account and password without modifying the account')
    args = parser.parse_args()
    assert os.geteuid() == 0 and (ROOT / "https.json").is_file()
    request = json.load(sys.stdin)
    identity = {"LOGIN": request["login"].strip().lower(), "NAME": request["name"].strip(),
                "PASSWORD": request["password"]}
    assert "@" in identity["LOGIN"] and identity["NAME"] and len(identity["PASSWORD"]) >= 24
    os.umask(0o077)
    with open("/run/lock/steps-environments.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        record = ROOT / f"preparation-access-{stamp}"
        record.mkdir()
        backup = record / "before.dump"
        with backup.open("xb") as stream:
            subprocess.run(["sudo", "-n", "-u", "postgres", "pg_dump", "-Fc", DB],
                           stdout=stream, check=True)
        copy = certify(backup, identity, args.verify_existing)
        (record / 'copy.json').write_text(json.dumps(copy, indent=2))
        print("T281_COPY_PLAN_EDIT_OK", flush=True)
        live = odoo(CONFIG, identity, exercise=False, verify_existing=args.verify_existing)
        assert live['versions'] == copy['versions']
        (record / 'live.json').write_text(json.dumps(live, indent=2))
        verify_https(identity, live)
        (record / "verified.json").write_text(json.dumps({"copy": copy, "live": live,
            "https_authenticated": True, "notifications_created": 0}, indent=2))
        print(f"T281_ACCESS_READY {record} {live['versions']}", flush=True)


if __name__ == "__main__":
    main()
