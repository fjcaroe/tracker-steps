"""Grant native Settings administration to an existing internal pilot account."""
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
from http.cookiejar import CookieJar
import json
import os
import secrets
import signal
import socket
import subprocess
import sys
import time
from urllib.error import URLError
from urllib.request import HTTPCookieProcessor, Request, build_opener, urlopen

from provision_ecoplantas_pilot_access import CONFIG, DB, ROLE, ROOT, isolated_pilot_copy


PROMOTE = """
from odoo import Command
import json

company = env.ref('base.main_company')
assert env.cr.dbname == 'ECOPLANTAS_PILOTO' and env['res.company'].search([]) == company
def stable_users():
    env.cr.execute('SELECT id, login, active, company_id, password FROM res_users ORDER BY id')
    return env.cr.fetchall()

def deliveries():
    env.cr.execute('SELECT (SELECT count(*) FROM mail_mail), (SELECT count(*) FROM mail_notification)')
    return env.cr.fetchone()

before = stable_users()
mail = deliveries()
users = env['res.users'].with_context(active_test=False, tracking_disable=True,
    mail_notrack=True, no_reset_password=True, mail_create_nosubscribe=True,
    mail_auto_subscribe_no_notify=True)
account = users.search([('login', '=', LOGIN)])
assert account.id == UID and account.active and not account.share and account.company_ids == company
settings = env.ref('base.group_system')
before_groups = account.groups_id
if settings not in before_groups:
    account.write({'groups_id': [Command.link(settings.id)]})
assert before_groups <= account.groups_id
assert account.has_group('base.group_system') and account.has_group('base.group_erp_manager')
if TEST_PASSWORD:
    account.password = TEST_PASSWORD
else:
    assert stable_users() == before, 'Identity, credentials and company must be unchanged'
    assert deliveries() == mail, 'Promotion must not generate mail or notices'

business = env(user=account, su=False, context=dict(env.context, allowed_company_ids=company.ids))
menu = env.ref('base.menu_action_res_users')
settings_menu = env.ref('base_setup.menu_config')
assert {menu.id, settings_menu.id} <= business['ir.ui.menu']._visible_menu_ids()
business['res.users'].browse(account.id).check_access('write')
preferences = business['res.users'].action_get()
view = env.ref('base.view_users_form_simple_modif')
arch = business['res.users'].get_view(view.id, 'form')['arch']
assert 'page_account_security' in arch and 'preference_change_password' in arch
modules = ['base', 'web', 'step_ecoplantas_greenhouse', 'step_nursery_operations']
versions = {m.name: m.latest_version for m in env['ir.module.module'].search(
    [('name', 'in', modules), ('state', '=', 'installed')])}
assert len(versions) == len(modules)
proof = {'uid': account.id, 'company': company.id, 'users_menu': menu.id,
         'settings_menu': settings_menu.id, 'settings_action': settings_menu.action.id,
         'preferences_view': view.id, 'versions': versions,
         'credentials_preserved': TEST_PASSWORD is None}
env.cr.commit()
env.registry.signal_changes()
print('T281_ADMIN_PROOF ' + json.dumps(proof))
"""


def command(config, *args):
    return ["sudo", "-n", "-u", ROLE, "/usr/bin/python3.10", str(ROOT / "runtime/odoo-bin"),
            *args, "-c", str(config), "-d", DB, "--workers=0", "--max-cron-threads=0",
            "--log-level=error"]


def promote(config, login, uid, test_password=None):
    local_copy = config.parent != ROOT
    assert local_copy == (test_password is not None)
    header = f"LOGIN = {login!r}\nUID = {uid!r}\nTEST_PASSWORD = {test_password!r}\n"
    process = subprocess.run(command(config, "shell", "--no-http"), input=header + PROMOTE,
                             cwd="/tmp", text=True, capture_output=True)
    lines = [line.removeprefix("T281_ADMIN_PROOF ") for line in process.stdout.splitlines()
             if line.startswith("T281_ADMIN_PROOF ")]
    if process.returncode or len(lines) != 1:
        frames = [line.strip() for line in process.stderr.splitlines() if 'File "<string>", line' in line]
        raise RuntimeError(f"Pilot role check failed in {'copy' if local_copy else 'pilot'}: {frames[-1:]}")
    return json.loads(lines[0])


@contextmanager
def copy_server(config):
    assert config.parent != ROOT
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    origin = f"http://127.0.0.1:{port}"
    process = subprocess.Popen(command(config, "--http-interface=127.0.0.1", f"--http-port={port}"),
                               cwd="/tmp", stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               start_new_session=True)
    try:
        for _ in range(90):
            if process.poll() is not None:
                raise RuntimeError("Isolated Odoo exited")
            try:
                with urlopen(origin + "/web/health", timeout=2):
                    break
            except (OSError, URLError):
                time.sleep(1)
        else:
            raise RuntimeError("Isolated Odoo did not start")
        yield origin
    finally:
        if process.poll() is None:
            os.killpg(process.pid, signal.SIGTERM)
            process.wait(timeout=20)


def verify_copy(origin, login, initial, proof):
    client = build_opener(HTTPCookieProcessor(CookieJar()))

    def rpc(route, params):
        data = json.dumps({"jsonrpc": "2.0", "method": "call", "id": 1, "params": params}).encode()
        request = Request(origin + route, data=data, headers={"Content-Type": "application/json"})
        with client.open(request, timeout=40) as response:
            result = json.load(response)
        if "error" in result:
            failure = result["error"].get("data", {}).get("name", "server error")
            raise RuntimeError(f"Pilot copy RPC failed at {route}: {failure}")
        return result.get("result")

    def authenticate(password):
        return rpc("/web/session/authenticate", {"db": DB, "login": login, "password": password})

    def call(model, method, *args, button=False):
        route = "call_button" if button else "call_kw"
        return rpc("/web/dataset/" + route, {"model": model, "method": method, "args": args, "kwargs": {}})

    info = authenticate(initial)
    uid = proof["uid"]
    assert info["uid"] == uid and info["is_system"]
    assert set(info["user_companies"]["allowed_companies"]) == {str(proof["company"])}
    with client.open(origin + "/web/webclient/load_menus/t281-admin", timeout=40) as response:
        menus = json.load(response)
    assert menus[str(proof["settings_menu"])]["actionID"] == proof["settings_action"]
    assert str(proof["users_menu"]) in menus
    action = call("res.users", "action_get")
    assert action["views"][0][0] == proof["preferences_view"]
    form = call("res.users", "get_view", proof["preferences_view"], "form")
    assert "preference_change_password" in form["arch"]
    assert call("res.users", "web_read", [uid], {"name": {}, "lang": {}})[0]["id"] == uid
    guard = call("res.users", "preference_change_password", [uid], button=True)
    assert guard["res_model"] == "res.users.identitycheck"
    check_id = guard["res_id"]
    assert call("res.users.identitycheck", "write", [check_id], {"password": initial})
    wizard = call("res.users.identitycheck", "run_check", [check_id], button=True)
    assert wizard["res_model"] == "change.password.own"
    updated = secrets.token_urlsafe(32)
    change_id = call("change.password.own", "create", {"new_password": updated, "confirm_password": updated})
    change = call("change.password.own", "change_password", [change_id], button=True)
    assert change["tag"] == "reload"
    assert authenticate(updated)["uid"] == uid
    rpc("/web/session/destroy", {})


def main():
    assert os.geteuid() == 0 and (ROOT / "https.json").is_file()
    request = json.load(sys.stdin)
    login = request["login"].strip().lower()
    uid = int(request["uid"])
    assert "@" in login and uid > 2
    os.umask(0o077)
    with open("/run/lock/steps-environments.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        evidence = ROOT / f"demo-admin-{stamp}"
        evidence.mkdir()
        backup = evidence / "before.dump"
        with backup.open("xb") as output:
            subprocess.run(["sudo", "-n", "-u", "postgres", "pg_dump", "-Fc", DB],
                           stdout=output, check=True)
        with isolated_pilot_copy(backup) as config:
            key = secrets.token_urlsafe(32)
            copy = promote(config, login, uid, key)
            with copy_server(config) as origin:
                verify_copy(origin, login, key, copy)
        (evidence / "copy.json").write_text(json.dumps({**copy, "native_password_flow": True}, indent=2))
        print(f"T281_COPY_NATIVE_PASSWORD_OK {evidence}", flush=True)
        live = promote(CONFIG, login, uid)
        assert live["versions"] == copy["versions"]
        (evidence / "live.json").write_text(json.dumps(live, indent=2))
        print(f"T281_DEMO_ADMIN_READY {evidence} {live}", flush=True)


if __name__ == "__main__":
    main()
