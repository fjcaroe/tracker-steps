"""Verify the native stock form and save a supplier document, only in the isolated copy."""
import json
import os
from pathlib import Path
import pwd
import signal
import subprocess
import time
import urllib.request
from xml.etree import ElementTree

from move_ecoplantas_to_development import odoo
import test_nursery_development as qa


FIELD = "step_supplier_document"


def exercise(conf, db, user, stage, origin, port=None):
    secret = stage / "supplier-document-session.json"
    account = pwd.getpwnam(user)
    with secret.open("x"):
        secret.chmod(0o600)
    os.chown(secret, account.pw_uid, account.pw_gid)
    prepare = f"""
import json
from pathlib import Path
from odoo import http
file = Path({str(secret)!r})
picking = env['stock.picking'].search([('name','=','BD1/INT/00012'),('company_id','=',527)])
assert len(picking) == 1 and picking.picking_type_code == 'internal'
menus = [env.ref('stock.menu_stock_root'),env.ref('step_nursery_operations.menu_nursery_tray_loan')]
users=env['res.users'].search([('active','=',True),('share','=',False),('id','!=',1)],order='id')
for reviewer in users:
    if picking.company_id not in reviewer.company_ids or not reviewer.has_group('stock.group_stock_user'):
        continue
    if set(menu.id for menu in menus) <= set(env['ir.ui.menu'].with_user(reviewer)._visible_menu_ids()):
        break
else:
    raise AssertionError('No authorized inventory reviewer')
current=http.root.session_store.new()
current.update({{'db':env.cr.dbname,'uid':reviewer.id,'login':reviewer.login,
 'context':dict(reviewer.with_user(reviewer).context_get(),allowed_company_ids=[picking.company_id.id]),
 'session_token':reviewer._compute_session_token(current.sid)}})
file.write_text(json.dumps({{'session_id':current.sid,'user_id':reviewer.id,'company_id':picking.company_id.id,
 'picking_id':picking.id,'menu_ids':[menu.id for menu in menus],
 'action_id':env.ref('stock.action_picking_tree_all').id,'form_id':env.ref('stock.view_picking_form').id}}))
http.root.session_store.save(current)
env.cr.rollback()
"""
    server = None
    log = None
    try:
        odoo(conf, db, user, qa.ODOO, stage / "session-create.log", prepare)
        session = json.loads(secret.read_text())
        cookie = f"session_id={session['session_id']}; cids={session['company_id']}"
        if port:
            assert db.startswith("ECOPLANTAS_DEV_QA_")
            log = (stage / "copy-web.log").open("w")
            server = subprocess.Popen(["sudo", "-u", user, "/usr/bin/python3.10", qa.ODOO,
                "-c", str(conf), "-d", db], stdout=log, stderr=subprocess.STDOUT,
                cwd="/tmp", start_new_session=True)

        def request(route, params=None):
            headers = {"Cookie": cookie, "Accept": "application/json"}
            body = None
            if params is not None:
                headers["Content-Type"] = "application/json"
                body = json.dumps({"jsonrpc": "2.0", "method": "call", "params": params, "id": 1}).encode()
            with urllib.request.urlopen(urllib.request.Request(origin + route, body, headers), timeout=120) as response:
                result = json.load(response)
            assert "error" not in result, result.get("error", {}).get("message")
            return result.get("result", result)

        for attempt in range(90):
            try:
                info = request("/web/session/get_session_info", {})
                break
            except (OSError, ValueError):
                if server is not None:
                    assert server.poll() is None, "Private webserver exited"
                if attempt == 89:
                    raise
                time.sleep(2)
        assert info["db"] == db and info["uid"] == session["user_id"]
        context = dict(info["user_context"], allowed_company_ids=[session["company_id"]],
                       tracking_disable=True, mail_create_nosubscribe=True, mail_create_nolog=True)

        def call(model, method, args=None, **kwargs):
            return request(f"/web/dataset/call_kw/{model}/{method}", {
                "model": model, "method": method, "args": args or [],
                "kwargs": dict(kwargs, context=context)})

        menu = request("/web/webclient/load_menus/t387")
        assert all(str(mid) in menu for mid in session["menu_ids"])
        action = request("/web/action/load", {"action_id": session["action_id"], "additional_context": context})
        assert action["res_model"] == "stock.picking"
        view = call("stock.picking", "get_views", views=[[session["form_id"], "form"]],
                    options={"action_id": session["action_id"]})["views"]["form"]["arch"]
        fields = ElementTree.fromstring(view).findall("./sheet/group/group/field[@name='step_supplier_document']")
        assert len(fields) == 1 and fields[0].get("invisible") == "picking_type_code == 'outgoing'"
        metadata = call("stock.picking", "fields_get", [[FIELD]], attributes=["type", "string"])[FIELD]
        assert metadata == {"type": "char", "string": "Documento proveedor"}
        original_fields = ["id", "picking_type_id", "picking_type_code", "location_id", "location_dest_id", "partner_id", "origin", "state", FIELD]
        original = call("stock.picking", "read", [[session["picking_id"]]], fields=original_fields)[0]
        assert original["picking_type_code"] == "internal"
        saved = False
        if port:
            spec = {"id": {}, "origin": {}, FIELD: {}, "state": {}}
            vals = {"picking_type_id": original["picking_type_id"][0], "location_id": original["location_id"][0],
                    "location_dest_id": original["location_dest_id"][0], "origin": "T387 QA documento origen",
                    FIELD: "000123-G"}
            created = call("stock.picking", "web_save", [[], vals], specification=spec)[0]
            assert created[FIELD] == "000123-G" and created["state"] == "draft"
            edited = call("stock.picking", "web_save", [[created["id"]], {FIELD: "F-000045"}], specification=spec)[0]
            assert edited[FIELD] == "F-000045" and edited["origin"] == vals["origin"]
            assert call("stock.picking", "web_read", [[created["id"]]], specification=spec)[0][FIELD] == "F-000045"
            assert call("stock.picking", "read", [[session["picking_id"]]], fields=original_fields)[0] == original
            saved = True
        proof = {"target": db, "company": session["company_id"], "form": session["form_id"],
                 "menus": session["menu_ids"], "action": session["action_id"], "sample": session["picking_id"],
                 "copy_save": saved, "passed": True}
        (stage / "supplier-document-http-proof.json").write_text(json.dumps(proof))
        return proof
    finally:
        if server is not None and server.poll() is None:
            os.killpg(server.pid, signal.SIGTERM)
            try:
                server.wait(timeout=15)
            except subprocess.TimeoutExpired:
                os.killpg(server.pid, signal.SIGKILL)
                server.wait(timeout=10)
        if log is not None:
            log.close()
        revoke = f"""
import json
from pathlib import Path
from odoo import http
file = Path({str(secret)!r})
if file.stat().st_size:
    current = http.root.session_store.get(json.loads(file.read_text())['session_id'])
    if current.get('db') == env.cr.dbname:
        http.root.session_store.delete(current)
env.cr.rollback()
"""
        try:
            odoo(conf, db, user, qa.ODOO, stage / "session-revoke.log", revoke)
        finally:
            secret.unlink(missing_ok=True)
