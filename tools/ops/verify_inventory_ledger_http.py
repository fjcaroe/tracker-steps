"""Exercise the native inventory ledger as an existing stock manager."""
import io
import json
import math
import os
from pathlib import Path
import pwd
import signal
import subprocess
import time
import urllib.parse
import urllib.request
from xml.etree import ElementTree
from zipfile import ZipFile

from move_ecoplantas_to_development import odoo
import test_nursery_development as qa


MODEL = "step.stock.inventory.ledger"
REPORT = "step_stock_inventory_ledger.inventory_ledger_pdf"


def exercise(conf, db, user, stage, origin, port=None):
    secret = stage / "inventory-ledger-session.json"
    account = pwd.getpwnam(user)
    with secret.open("x"):
        secret.chmod(0o600)
    os.chown(secret, account.pw_uid, account.pw_gid)
    prepare = f"""
import json
from datetime import date, timedelta
from pathlib import Path
from odoo import http, fields
from odoo.tools import float_is_zero

file = Path({str(secret)!r})
model = env['step.stock.inventory.ledger']
menu = env.ref('step_stock_inventory_ledger.menu_inventory_ledger')
tray_menu = env.ref('step_nursery_inventory_ledger.menu_tray_inventory_ledger', raise_if_not_found=False)
statement_menu = env.ref('step_nursery_inventory_ledger.menu_tray_contact_statement', raise_if_not_found=False)
menus = [item for item in (menu, tray_menu, statement_menu) if item]
users = env['res.users'].search([('active','=',True),('share','=',False),('id','!=',1)], order='id')
layers = env['stock.valuation.layer']
example = layers.search([('company_id','=',527),('product_id','=',18)], limit=1) if tray_menu else layers.browse()
if example:
    candidates = [example]
    first, last = date(2026, 11, 1), date(2026, 12, 22)
else:
    candidates = layers.search([('quantity','>',0)], order='company_id,create_date desc', limit=200)
    last = fields.Date.context_today(model)
    first = last - timedelta(days=90)
for layer in candidates:
    for reviewer in users:
        if layer.company_id not in reviewer.company_ids or not reviewer.has_group('stock.group_stock_manager'):
            continue
        allowed = env['ir.ui.menu'].with_user(reviewer).with_context(allowed_company_ids=layer.company_id.ids)._visible_menu_ids()
        if not set(menu.id for menu in menus) <= set(allowed):
            continue
        product = layer.product_id.with_user(reviewer).with_context(allowed_company_ids=layer.company_id.ids)
        if not product.with_context(active_test=False).search_count([('id','=',product.id)]):
            continue
        break
    else:
        continue
    break
else:
    raise AssertionError('No authorized inventory manager with a valued product')
company = layer.company_id
product = layer.product_id
model = model.with_user(reviewer).with_company(company).with_context(allowed_company_ids=company.ids)
values = {{'date_from':first,'date_to':last,'product_ids':[(6,0,product.ids)]}}
wizard = model.create(values)
report, = wizard._report_data()
start, end = wizard._boundaries()
native = env['stock.valuation.layer'].search([('company_id','=',company.id),
    ('product_id','=',product.id),('create_date','<',end)])
native_qty, native_value = sum(native.mapped('quantity')), sum(native.mapped('value'))
assert float_is_zero(report['qty']-native_qty, precision_rounding=product.uom_id.rounding)
assert company.currency_id.is_zero(report['value']-native_value)
assert len(report['rows']) > 1 or report['rows'][0]['qty'] or report['rows'][0]['value']
scope_result = None
if example:
    location = env['stock.location'].browse(5808).exists()
    if location:
        filtered = model.create(dict(values,location_ids=[(6,0,location.ids)]))
        row, = filtered._report_data()
        assert row['rows']
        scope_result = {{'location':location.id,'quantity':row['qty'],'value':row['value']}}
if tray_menu:
    tray = model.with_context(default_tray_only=True).create({{'date_from':first,'date_to':last}})
    assert tray.tray_only and ('step_nursery_returnable_tray','=',True) in tray._product_filter()
    tray_report = tray._report_data()
    tray_products = env['product.product'].with_user(reviewer).with_company(company).with_context(
        active_test=False,allowed_company_ids=company.ids).search(tray._product_filter())
    assert all(group['product'] in tray_products.mapped('display_name') for group in tray_report)
statement_result = None
if statement_menu:
    last_statement = fields.Date.context_today(model)
    first_statement = last_statement.replace(day=1)
    contact_moves = env['stock.move'].search([
        ('company_id','=',company.id), ('state','=','done'),
        ('product_id.step_nursery_returnable_tray','=',True),
        '|', ('picking_id.partner_id','!=',False), ('partner_id','!=',False),
    ], order='date desc,id desc', limit=200)
    for contact_move in contact_moves:
        contact = contact_move.picking_id.partner_id or contact_move.partner_id
        if contact.company_id and contact.company_id not in company.parent_ids:
            continue
        statement = model.with_context(default_tray_only=True, default_contact_statement=True).create({{
            'contact_id':contact.id,'date_from':first_statement,'date_to':last_statement,
        }})
        groups = statement._report_data()
        if not groups or not any(len(group['rows']) > 1 for group in groups):
            continue
        assert all(row['contact'] == contact.display_name for group in groups for row in group['rows'][1:])
        for group in groups:
            assert float_is_zero(group['qty'] - group['rows'][0]['qty'] - group['totals']['qty_in']
                                 + group['totals']['qty_out'], precision_rounding=0.000001)
            assert company.currency_id.is_zero(group['value'] - group['rows'][0]['value']
                                               - group['totals']['val_in'] + group['totals']['val_out'])
        statement_result = {{'contact_id':contact.id,'contact_name':contact.display_name,'products':len(groups),
            'rows':sum(len(group['rows'])-1 for group in groups),'date_from':first_statement.isoformat(),
            'date_to':last_statement.isoformat(),'quantity':sum(group['qty'] for group in groups),
            'value':sum(group['value'] for group in groups),
            'action':env.ref('step_nursery_inventory_ledger.action_tray_contact_statement').id}}
        break
    assert statement_result, 'Existing tray movement with a visible contact required'
current = http.root.session_store.new()
current.update({{'db':env.cr.dbname,'uid':reviewer.id,'login':reviewer.login,
 'context':dict(reviewer.with_user(reviewer).context_get(),allowed_company_ids=company.ids),
 'session_token':reviewer._compute_session_token(current.sid)}})
file.write_text(json.dumps({{'session_id':current.sid,'uid':reviewer.id,'company':company.id,
 'product':product.id,'example':bool(example),'scope_result':scope_result,
 'date_from':first.isoformat(),'date_to':last.isoformat(),
 'native_qty':native_qty,'native_value':native_value,'rows':len(report['rows']),
 'menu_ids':[menu.id for menu in menus],
 'action':env.ref('step_stock_inventory_ledger.action_inventory_ledger').id,
 'tray_action':env.ref('step_nursery_inventory_ledger.action_tray_inventory_ledger').id if tray_menu else None,
 'statement':statement_result,
 'form':env.ref('step_stock_inventory_ledger.view_inventory_ledger_form').id}}))
http.root.session_store.save(current)
env.cr.rollback()
"""
    server = log = None
    wizard_id = None
    try:
        odoo(conf, db, user, qa.ODOO, stage / "session-create.log", prepare)
        session = json.loads(secret.read_text())
        cookie = f"session_id={session['session_id']}; cids={session['company']}"
        if port:
            assert db.startswith("ECOPLANTAS_DEV_QA_")
            log = (stage / "copy-web.log").open("w")
            server = subprocess.Popen([
                "sudo", "-u", user, "/usr/bin/python3.10", qa.ODOO,
                "-c", str(conf), "-d", db,
            ], stdout=log, stderr=subprocess.STDOUT, cwd="/tmp", start_new_session=True)

        def request(route, params=None, binary=False):
            headers = {"Cookie": cookie}
            data = None
            if params is not None:
                headers["Content-Type"] = "application/json"
                data = json.dumps({"jsonrpc": "2.0", "method": "call", "params": params, "id": 1}).encode()
            with urllib.request.urlopen(urllib.request.Request(origin + route, data, headers), timeout=180) as response:
                if binary:
                    return response.read()
                result = json.load(response)
            assert "error" not in result, result.get("error", {}).get("data", {}).get("message")
            return result.get("result", result)

        for attempt in range(90):
            try:
                info = request("/web/session/get_session_info", {})
                break
            except (OSError, ValueError):
                if server:
                    assert server.poll() is None
                if attempt == 89:
                    raise
                time.sleep(2)
        assert info["db"] == db and info["uid"] == session["uid"]
        context = dict(info["user_context"], allowed_company_ids=[session["company"]])

        def call(method, args=None, **kwargs):
            return request(f"/web/dataset/call_kw/{MODEL}/{method}", {
                "model": MODEL, "method": method, "args": args or [],
                "kwargs": {"context": context, **kwargs}})

        menus = request("/web/webclient/load_menus/t388")
        assert all(str(mid) in menus for mid in session["menu_ids"])
        action = request("/web/action/load", {"action_id": session["action"], "additional_context": context})
        assert action["res_model"] == MODEL
        view = call("get_views", views=[[session["form"], "form"]],
                    options={"action_id": session["action"]})["views"]["form"]["arch"]
        form = ElementTree.fromstring(view)
        assert {"date_from", "date_to", "category_ids", "product_ids", "warehouse_ids", "location_ids"} <= {
            element.get("name") for element in form.findall(".//field")}
        assert {"action_pdf", "action_xlsx"} <= {element.get("name") for element in form.findall(".//button")}
        if session["tray_action"]:
            tray_action = request("/web/action/load", {"action_id": session["tray_action"], "additional_context": context})
            assert tray_action["res_model"] == MODEL and "default_tray_only" in tray_action["context"]
            defaults = call("default_get", [["tray_only"]], context=dict(context, default_tray_only=True))
            assert defaults["tray_only"] is True
        wizard_id = call("create", [{
            "date_from": session["date_from"], "date_to": session["date_to"],
            "product_ids": [[6, 0, [session["product"]]]],
        }])
        assert isinstance(wizard_id, int)
        download = call("action_xlsx", [[wizard_id]])
        excel = request(download["url"], binary=True)
        with ZipFile(io.BytesIO(excel)) as book:
            assert "xl/worksheets/sheet1.xml" in book.namelist()
            assert b"Inventario inicial" in book.read("xl/sharedStrings.xml")
            namespace = {"x": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
            strings = ElementTree.fromstring(book.read("xl/sharedStrings.xml"))
            labels = ["".join(node.itertext()) for node in strings.findall("x:si", namespace)]
            total_index = str(labels.index("Totales / saldo final"))
            sheet = ElementTree.fromstring(book.read("xl/worksheets/sheet1.xml"))
            totals = [row for row in sheet.findall(".//x:row", namespace) if any(
                cell.get("t") == "s" and cell.findtext("x:v", namespaces=namespace) == total_index
                for cell in row.findall("x:c", namespace))]
            row, = totals
            cells = {cell.get("r"): cell.findtext("x:v", namespaces=namespace)
                     for cell in row.findall("x:c", namespace)}
            excel_qty = float(cells["I" + row.get("r")])
            excel_value = float(cells["M" + row.get("r")])
            assert math.isclose(excel_qty, session["native_qty"], abs_tol=1e-6)
            assert math.isclose(excel_value, session["native_value"], abs_tol=1e-6)
        pdf_action = call("action_pdf", [[wizard_id]])
        assert pdf_action["report_name"] == REPORT
        assert pdf_action["context"]["allowed_company_ids"] == [session["company"]]
        query = urllib.parse.urlencode({"context": json.dumps(pdf_action["context"])})
        pdf = request(f"/report/pdf/{REPORT}/{wizard_id}?{query}", binary=True)
        assert pdf.startswith(b"%PDF") and len(pdf) > 1000
        (stage / "ledger.xlsx").write_bytes(excel)
        (stage / "ledger.pdf").write_bytes(pdf)
        for name in ("ledger.xlsx", "ledger.pdf"):
            (stage / name).chmod(0o600)
        assert call("unlink", [[wizard_id]])
        wizard_id = None
        statement = session.get("statement")
        if statement:
            action = request("/web/action/load", {"action_id": statement["action"], "additional_context": context})
            assert action["res_model"] == MODEL and "default_contact_statement" in action["context"]
            statement_context = dict(context, default_tray_only=True, default_contact_statement=True)
            defaults = call("default_get", [["tray_only", "contact_statement"]], context=statement_context)
            assert defaults["tray_only"] and defaults["contact_statement"]
            fields_in_group = [element.get("name") for element in form.findall(".//group/group/field")]
            assert fields_in_group.index("contact_id") < fields_in_group.index("date_from")
            wizard_id = call("create", [{"date_from": statement["date_from"], "date_to": statement["date_to"],
                                         "contact_id": statement["contact_id"]}], context=statement_context)
            download = call("action_xlsx", [[wizard_id]])
            statement_excel = request(download["url"], binary=True)
            with ZipFile(io.BytesIO(statement_excel)) as book:
                assert b"Cartola por cliente" in book.read("xl/workbook.xml")
                strings = ElementTree.fromstring(book.read("xl/sharedStrings.xml"))
                labels = ["".join(node.itertext()) for node in strings.findall("x:si", namespace)]
                assert "Contacto: " + statement["contact_name"] in labels
                total_index = str(labels.index("Totales / saldo final"))
                sheet = ElementTree.fromstring(book.read("xl/worksheets/sheet1.xml"))
                totals = [row for row in sheet.findall(".//x:row", namespace) if any(
                    cell.get("t") == "s" and cell.findtext("x:v", namespaces=namespace) == total_index
                    for cell in row.findall("x:c", namespace))]
                assert len(totals) == statement["products"]
                qty = value = 0
                for row in totals:
                    cells = {cell.get("r"): cell.findtext("x:v", namespaces=namespace)
                             for cell in row.findall("x:c", namespace)}
                    qty += float(cells["I" + row.get("r")])
                    value += float(cells["M" + row.get("r")])
                assert math.isclose(qty, statement["quantity"], abs_tol=1e-6)
                assert math.isclose(value, statement["value"], abs_tol=1e-6)
            statement_pdf_action = call("action_pdf", [[wizard_id]])
            assert statement_pdf_action["name"] == "Cartola por cliente"
            statement_query = urllib.parse.urlencode({"context": json.dumps(statement_pdf_action["context"])})
            statement_html = request(f"/report/html/{REPORT}/{wizard_id}?{statement_query}", binary=True)
            assert b"Cartola por cliente" in statement_html
            statement_pdf = request(f"/report/pdf/{REPORT}/{wizard_id}?{statement_query}", binary=True)
            assert statement_pdf.startswith(b"%PDF") and len(statement_pdf) > 1000
            for filename, content in (("cartola.xlsx", statement_excel), ("cartola.pdf", statement_pdf)):
                (stage / filename).write_bytes(content)
                (stage / filename).chmod(0o600)
            assert call("unlink", [[wizard_id]])
            wizard_id = None
            statement.update(pdf_bytes=len(statement_pdf), xlsx_bytes=len(statement_excel))
            statement.pop("contact_name")
        proof = {k: v for k, v in session.items() if k not in ("session_id", "uid")}
        proof.update(passed=True, pdf_bytes=len(pdf), xlsx_bytes=len(excel),
                     xlsx_quantity=excel_qty, xlsx_value=excel_value)
        (stage / "inventory-ledger-http-proof.json").write_text(json.dumps(proof))
        return proof
    finally:
        if server is not None and server.poll() is None:
            os.killpg(server.pid, signal.SIGTERM)
            try:
                server.wait(timeout=15)
            except subprocess.TimeoutExpired:
                os.killpg(server.pid, signal.SIGKILL)
                server.wait(timeout=10)
        if log:
            log.close()
        revoke = f"""
import json
from pathlib import Path
from odoo import http
file = Path({str(secret)!r})
if file.stat().st_size:
    session = json.loads(file.read_text())
    current = http.root.session_store.get(session['session_id'])
    if current.get('db') == env.cr.dbname:
        http.root.session_store.delete(current)
    if {wizard_id!r}:
        wizard = env['step.stock.inventory.ledger'].with_user(session['uid']).with_context(
            allowed_company_ids=[session['company']]).browse({wizard_id!r}).exists()
        if wizard:
            wizard.unlink()
            env.cr.commit()
env.cr.rollback()
"""
        try:
            odoo(conf, db, user, qa.ODOO, stage / "session-revoke.log", revoke)
        finally:
            secret.unlink(missing_ok=True)
