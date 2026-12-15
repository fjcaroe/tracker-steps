"""Temporary loopback review of delivered forms and ticket comments, without credentials in the browser."""
import argparse
import configparser
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import signal
import subprocess
import time
from urllib.parse import urlsplit

from review_management_panel import is_read_request
from move_ecoplantas_to_development import odoo


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("environment", choices=("development", "steps"))
    parser.add_argument("--company-id", type=int)
    parser.add_argument("--user-id", type=int)
    parser.add_argument("--port", type=int, default=18229)
    parser.add_argument("--minutes", type=int, default=25)
    args = parser.parse_args()
    assert os.geteuid() == 0 and 1024 <= args.port <= 65535 and 1 <= args.minutes <= 30
    target = json.loads((Path(__file__).with_name("environments.json")).read_text())["environments"][args.environment]
    config = configparser.ConfigParser(interpolation=None)
    config.read(target["config"])
    assert config["options"]["db_name"] == target["database"]
    os_user = subprocess.check_output(["systemctl", "show", "--value", "-p", "User", target["service"]], text=True).strip()
    work = Path("/tmp/pending-review-%s" % os.getpid())
    work.mkdir(mode=0o711)
    secret = work / "session.json"
    secret.touch(mode=0o600)
    import pwd
    account = pwd.getpwnam(os_user)
    os.chown(secret, account.pw_uid, account.pw_gid)
    source = f"""
import json
from pathlib import Path
from odoo import http
company = env['res.company'].browse({args.company_id!r}).exists() if {bool(args.company_id)!r} else env.company
user = env['res.users'].browse({args.user_id!r}).exists() if {bool(args.user_id)!r} else (
    company.user_ids & env.ref('step_nursery_operations.group_nursery_operator').users
    & env.ref('mrp.group_mrp_manager').users & env.ref('account.group_account_manager').users
).filtered(lambda row: row.active and not row.share)[:1]
assert user and user.active and not user.share and company in user.company_ids
session = http.root.session_store.new()
session.update({{'db': env.cr.dbname, 'uid': user.id, 'login': user.login,
    'context': dict(user.with_user(user).context_get(), allowed_company_ids=company.ids),
    'session_token': user._compute_session_token(session.sid)}})
http.root.session_store.save(session)
Path({str(secret)!r}).write_text(json.dumps({{'session_id': session.sid, 'company_id': company.id}}))
actions = {{}}
if {args.environment == 'development'!r}:
    for name in ('operational_panel', 'maquila_manufacturing', 'service_bill', 'manufacturing'):
        actions[name] = env.ref('step_nursery_operations.menu_nursery_' + name).action.id
print('REVIEW_ACTIONS ' + json.dumps(actions))
env.cr.rollback()
"""
    auth = None
    server = None
    try:
        output = odoo(Path(target["config"]), target["database"], os_user, "/opt/odoo18/odoo-bin", work / "session.log", source)
        for line in output.splitlines():
            if line.startswith("REVIEW_ACTIONS "):
                print(line, flush=True)
        auth = json.loads(secret.read_text())
        host = "soporte.stepsapp.cl" if args.environment == "steps" else urlsplit(target["url"]).hostname

        class Proxy(BaseHTTPRequestHandler):
            def log_message(self, *unused):
                pass

            def forward(self):
                path = urlsplit(self.path).path
                length = int(self.headers.get("Content-Length", 0))
                if length > 2_000_000:
                    self.send_error(413)
                    return
                body = self.rfile.read(length) if length else b""
                if path == "/web/dataset/call_kw/iot.channel/get_iot_channel":
                    payload = json.loads(body)
                    data = json.dumps({"jsonrpc": "2.0", "id": payload.get("id"), "result": ""}).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return
                if self.command == "POST":
                    allowed = is_read_request(self.path, body)
                    allowed |= args.environment == "steps" and path in (
                        "/mail/chatter_fetch", "/mail/thread/data", "/portal/chatter_init", "/portal/chatter_fetch")
                    try:
                        params = json.loads(body).get("params", {})
                        method, model = params.get("method"), params.get("model")
                        allowed |= model in ("step.nursery.service.bill", "step.nursery.output.consume", "mrp.production", "step.nursery.operational.panel", "stock.warehouse.orderpoint") and method in ("default_get", "onchange")
                        # Only this owner-scoped transient may persist during live review.
                        allowed |= model == "step.nursery.operational.panel" and method in (
                            "web_save", "action_refresh", "action_select_week", "action_select_month", "action_select_season")
                    except (ValueError, AttributeError):
                        pass
                    if not allowed:
                        print("REVIEW_BLOCKED " + path, flush=True)
                        self.send_error(403, "Read-only delivery review")
                        return
                if self.command == "GET" and not (
                    path in ("/web", "/odoo", "/web/manifest.webmanifest", "/web/service-worker.js", "/my",
                             "/steps-maq", "/steps-maq/masters")
                    or path.startswith(("/odoo/", "/helpdesk/ticket/", "/web/assets/", "/web/bundle/", "/web/image", "/web/content/",
                                        "/web/webclient/", "/website/translations/", "/mail/avatar/", "/bus/websocket_worker_bundle")) or "/static/" in path
                ):
                    print("REVIEW_BLOCKED_GET " + path, flush=True)
                    self.send_error(403)
                    return
                headers = {k: v for k, v in self.headers.items()
                           if k.lower() not in ("cookie", "host", "connection", "accept-encoding", "origin")}
                headers.update(Host=host, Cookie="session_id=" + auth["session_id"] + "; cids=" + str(auth["company_id"]),
                               Connection="close", **{"X-Forwarded-Proto": "https"})
                connection = http.client.HTTPConnection("127.0.0.1", target["port"], timeout=90)
                try:
                    connection.request(self.command, self.path, body=body or None, headers=headers)
                    response = connection.getresponse()
                    data = response.read()
                    self.send_response(response.status)
                    for name, value in response.getheaders():
                        if name.lower() not in ("set-cookie", "content-length", "transfer-encoding", "connection"):
                            if name.lower() == "location" and urlsplit(value).hostname == host:
                                parsed = urlsplit(value)
                                value = parsed.path + ("?" + parsed.query if parsed.query else "")
                            self.send_header(name, value)
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                finally:
                    connection.close()

            do_GET = forward
            do_POST = forward

        server = ThreadingHTTPServer(("127.0.0.1", args.port), Proxy)
        server.daemon_threads = True
        server.timeout = 1
        stopped = False

        def stop(*unused):
            nonlocal stopped
            stopped = True

        signal.signal(signal.SIGTERM, stop)
        signal.signal(signal.SIGINT, stop)
        (work / "proxy.pid").write_text(str(os.getpid()))
        print("PENDING_REVIEW_READY http://127.0.0.1:%s/odoo" % args.port, flush=True)
        deadline = time.monotonic() + args.minutes * 60
        while not stopped and time.monotonic() < deadline:
            server.handle_request()
    finally:
        if server:
            server.server_close()
        if auth:
            cleanup = f"""
from odoo import http
session = http.root.session_store.get({auth['session_id']!r})
assert session.get('db') == env.cr.dbname
http.root.session_store.delete(session)
env.cr.rollback()
"""
            odoo(Path(target["config"]), target["database"], os_user, "/opt/odoo18/odoo-bin", work / "cleanup.log", cleanup)
        secret.unlink(missing_ok=True)
        print("PENDING_REVIEW_REMOVED", flush=True)


if __name__ == "__main__":
    main()
