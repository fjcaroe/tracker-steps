"""Verify the nursery home and native bench fields under an existing reviewer."""
import json
import os
import pwd
import signal
import subprocess
import time
from pathlib import Path

from release_nursery_review import MODULE, ODOO, PORTAL, odoo

CHECKS = {"home_menu", "bench_form", "home_browser", "home_navigation", "home_mobile", "executive_home", "production_progress", "purchase_requirements", "loss_report", "location_sectors", "sales_program", "home_dashboard", "workorder_cost_form", "finished_production_form"}


def session(conf, db, user, stage, company_id, *, port=None, revoke=False, replacement=None, purchase_case=None):
    secret = stage / ("home-qa-session.json" if port else "home-live-session.json")
    if not revoke:
        account = pwd.getpwnam(user)
        with secret.open("x"):
            secret.chmod(0o600)
        os.chown(secret, account.pw_uid, account.pw_gid)
    source = f"""
import json
from pathlib import Path
from lxml import etree
from odoo import http
file = Path({str(secret)!r})
if {revoke!r}:
    if file.stat().st_size:
        browser_session = http.root.session_store.get(json.loads(file.read_text())["session_id"])
        if browser_session.get("db") == env.cr.dbname:
            http.root.session_store.delete(browser_session)
else:
    company = env["res.company"].browse({company_id}).exists()
    possible = company.user_ids & env.ref("{MODULE}.group_nursery_operator").users & env.ref("mrp.group_mrp_manager").users
    possible &= env.ref("{MODULE}.group_nursery_manager").users
    reviewer = possible.filtered(lambda u: u.active and not u.share and u.has_group("account.group_account_user")
                                 and u.has_group("purchase.group_purchase_user"))[:1]
    assert company.step_nursery_company and reviewer
    review = env(user=reviewer.id, su=False, context=dict(env.context, allowed_company_ids=company.ids))
    root = review.ref("{MODULE}.menu_nursery_root")
    start = review.ref("{MODULE}.menu_nursery_home")
    home = review.ref("{MODULE}.action_nursery_home")
    assert root.action == start.action == home and home.tag == "step_nursery_home"
    assert start.id in review["ir.ui.menu"].load_menus(False)[root.id]["children"]
    plan_model = review["step.nursery.plan"]
    view = etree.fromstring(plan_model.get_view(view_id=review.ref("{MODULE}.view_nursery_plan_form").id,
                                              view_type="form")["arch"])
    assert view.xpath("//field[@name='bench_id'][not(ancestor::field[@name='slot_ids'])]")
    assert view.xpath("//field[@name='slot_ids']//field[@name='bench_id']")
    assert review["step.nursery.event"]._fields["bench_id"].comodel_name == "stock.location"
    metrics = review["step.nursery.operational.panel"].get_home_overview()
    assert set(("plans", "trays", "without_production", "materials_consumed", "materials_over_standard")) <= metrics.keys()
    assert metrics["executive_allowed"]
    summary = review["step.nursery.operational.panel"].get_executive_overview()
    assert {{"amounts", "sales_ranking", "margin_ranking", "budget", "cost", "tables"}} <= summary.keys()
    tables = summary["tables"]
    assert {{"species_options", "rows", "total", "planned_sales"}} <= tables.keys()
    assert tables["species_options"]
    selected = tables["species_options"][0]["id"]
    filtered = review["step.nursery.operational.panel"].get_executive_overview(
        summary["date_from"], summary["date_to"], selected)["tables"]
    assert all(row["species_id"] == selected for row in filtered["rows"])
    operational = review["step.nursery.operational.panel"].get_home_operations()
    assert {{"rows", "total", "species_options"}} <= operational.keys()
    assert all(row["variation"] == row["actual_cost"] - row["standard_cost"] for row in operational["rows"])
    assert operational["total"]["actual_cost"] == sum(row["actual_cost"] for row in operational["rows"])
    progress = review.ref("{MODULE}.menu_nursery_progress")
    operations = review.ref("{MODULE}.menu_nursery_operations")
    assert progress.id in review["ir.ui.menu"].load_menus(False)[operations.id]["children"]
    production = review["mrp.production"]
    list_arch = etree.fromstring(production.get_view(view_id=progress.action.view_id.id, view_type="list")["arch"])
    assert list_arch.xpath("//field[@name='step_nursery_current_workorder_id']")
    assert list_arch.xpath("//field[@name='step_nursery_progress_pct']")
    form_arch = etree.fromstring(production.get_view(view_type="form")["arch"])
    assert form_arch.xpath("//page[@name='step_nursery']//field[@name='step_nursery_current_workorder_id']")
    assert form_arch.xpath("//button[@name='action_nursery_generic_allocate']")
    assert form_arch.xpath("//page[@name='step_nursery_cost_summary']//field[@name='step_nursery_total_cost']")
    assert form_arch.xpath("//page[@name='step_nursery_output']//field[@name='step_nursery_finished_output_ids']")
    cost_order = production.search([("company_id", "=", company.id),
                                   ("step_is_nursery_manufacturing", "=", True),
                                   ("step_nursery_plan_ids.stage_ids", "!=", False),
                                   ("workorder_ids", "!=", False), ("state", "not in", ["done", "cancel"])],
                                  order="id", limit=1)
    assert cost_order
    wo = review["mrp.workorder"]
    work_arch = etree.fromstring(wo.get_view(view_id=review.ref("mrp.mrp_production_workorder_form_view_inherit").id,
                                              view_type="form")["arch"])
    for field in ("step_nursery_contract_rate", "step_nursery_employee_cost", "step_nursery_equipment_id",
                  "step_nursery_equipment_total", "step_nursery_actual_material_cost",
                  "step_nursery_other_cost_ids", "step_nursery_allocated_cost_ids"):
        assert work_arch.xpath("//field[@name=$field]", field=field), field
    for key in ("menu_nursery_purchase_requirements", "menu_nursery_loss_report"):
        selected = review.ref("{MODULE}." + key)
        assert selected.id in review["ir.ui.menu"].load_menus(False)[selected.parent_id.id]["children"]
        wizard = review[selected.action.res_model]
        assert etree.fromstring(wizard.get_view(view_type="form")["arch"]).xpath("//button[@name='action_open']")
    location = review["stock.location"]
    location_form = etree.fromstring(location.get_view(view_type="form")["arch"])
    locations = location_form.xpath("//page[@name='nursery_sectors']//field[@name='child_ids']")
    assert locations
    for field in ("step_nursery_sector_number", "barcode", "name", "step_nursery_area_m2", "step_nursery_tray_capacity"):
        assert locations[0].xpath(".//field[@name=$name]", name=field), field
    location_menu = review.ref("{MODULE}.menu_nursery_growing_locations")
    assert location_menu.action.res_model == "stock.location"
    program_menu = review.ref("{MODULE}.menu_nursery_sales_program")
    sale_menu = review.ref("{MODULE}.menu_nursery_sale_orders")
    sowing_menu = review.ref("{MODULE}.menu_nursery_sowing", raise_if_not_found=False)
    if sowing_menu:
        assert sale_menu.parent_id == sowing_menu
        assert program_menu.parent_id.parent_id == sowing_menu.parent_id
        assert program_menu.parent_id.sequence < sowing_menu.sequence
    else:
        assert program_menu.sequence < sale_menu.sequence and program_menu.parent_id == sale_menu.parent_id
    report_action = review.ref("{MODULE}.action_nursery_sales_program_report")
    program = review[program_menu.action.res_model]
    form = etree.fromstring(program.get_view(view_type="form")["arch"])
    assert form.xpath("//field[@name='generic']") and form.xpath("//button[@name='action_add_product']")
    assert form.xpath("//field[@name='program_type']")
    program_report = review[report_action.res_model].get_views(report_action.views, options={{"action_id": report_action.id}})["views"]
    assert {{"gantt", "pivot", "list"}} <= program_report.keys()
    plan = plan_model.search([("company_id", "=", company.id), ("greenhouse_id", "!=", False)], limit=1)
    assert plan
    purchase = None
    if {purchase_case!r}:
        orders = review["purchase.order"].browse({purchase_case!r}).exists()
        billed, pending = orders
        assert orders.company_id == company and review.ref("purchase.menu_purchase_root").id in review["ir.ui.menu"]._visible_menu_ids()
        for order in orders:
            assert order.picking_ids and all(picking.state == "done" for picking in order.picking_ids)
            assert order.action_view_picking()["res_id"] == order.picking_ids.id
        assert billed.step_nursery_can_view_bill and not billed.step_nursery_can_create_bill
        assert pending.step_nursery_can_create_bill and not pending.step_nursery_can_view_bill
        invoice = billed.action_view_nursery_bill()["res_id"]
        assert invoice in billed.invoice_ids.ids
        purchase = {{"billed": billed.id, "bill": invoice, "pending": pending.id, "receipt": pending.picking_ids.id}}
        if {bool(port)!r}:
            # Exercise the actual billable order only on a neutralized copy. Never
            # commit a bill or use the draft to change the subsequent browser test.
            assert env.cr.dbname.startswith("ECOPLANTAS_DEV_QA_nf")
            with env.cr.savepoint() as sp:
                pending.with_context(tracking_disable=True, mail_create_nosubscribe=True).action_create_invoice()
                bill = pending.invoice_ids.filtered(lambda move: move.state != "cancel").ensure_one()
                assert bill.state == "draft" and bill.move_type == "in_invoice"
                assert bill.invoice_line_ids.purchase_line_id.order_id == pending
                assert not pending.currency_id.compare_amounts(bill.amount_total, pending.amount_total)
                assert pending.step_nursery_can_view_bill and not pending.step_nursery_can_create_bill
                assert pending.action_view_nursery_bill()["res_id"] == bill.id
                print("NURSERY_PURCHASE_DRAFT_OK", bill.amount_total)
                sp.rollback()
            assert pending.step_nursery_can_create_bill and not pending.step_nursery_can_view_bill
    path = f"/odoo/action-{{home.id}}?cids={{company.id}}"
    browser_session = http.root.session_store.new()
    browser_session.update({{"db": env.cr.dbname, "uid": reviewer.id, "login": reviewer.login,
        "context": dict(reviewer.with_user(reviewer).context_get(), allowed_company_ids=company.ids),
        "session_token": reviewer._compute_session_token(browser_session.sid)}})
    http.root.session_store.save(browser_session)
    file.write_text(json.dumps({{"session_id": browser_session.sid, "company": company.id, "database": env.cr.dbname,
                                "origin": {"http://127.0.0.1:" + str(port) if port else PORTAL!r},
                                "path": path, "plan_id": plan.id, "cost_mo_id": cost_order.id, "counts": metrics,
                                "replacement": {replacement!r}, "purchase": purchase}}))
    print("NURSERY_HOME_FORM_OK")
env.cr.rollback()
"""
    log = stage / (secret.stem + ("-revoke.log" if revoke else "-session.log"))
    result = odoo(conf, db, user, ODOO, log, source)
    if revoke:
        secret.unlink()
    else:
        assert "NURSERY_HOME_FORM_OK" in result
        print("NURSERY_HOME_FORM_OK", flush=True)


def browse_copy(conf, db, user, stage, company_id, port, *, required=CHECKS, replacement=None, purchase_case=None):
    session(conf, db, user, stage, company_id, port=port, replacement=replacement, purchase_case=purchase_case)
    proof_path = stage / "home-browser-proof.json"
    ready = stage / "home-browser-port"
    with (stage / "home-browser-server.log").open("w") as log:
        server = subprocess.Popen(
            ["sudo", "-u", user, "/usr/bin/python3.10", ODOO, "-c", str(conf), "-d", db],
            stdout=log, stderr=subprocess.STDOUT, cwd="/tmp", start_new_session=True,
        )
        try:
            ready.write_text(str(port))
            print("NURSERY_HOME_BROWSER_READY", port, flush=True)
            for _ in range(180):
                assert server.poll() is None, "QA browser server exited"
                if proof_path.is_file():
                    proof = json.loads(proof_path.read_text())
                    assert proof["target"] == db and required <= set(proof["passed"])
                    return proof
                time.sleep(5)
            raise TimeoutError("Home browser verification was not received")
        finally:
            try:
                if server.poll() is None:
                    os.killpg(server.pid, signal.SIGTERM)
                    try:
                        server.wait(timeout=15)
                    except subprocess.TimeoutExpired:
                        os.killpg(server.pid, signal.SIGKILL)
                        server.wait(timeout=10)
            finally:
                session(conf, db, user, stage, company_id, port=port, revoke=True)
                ready.unlink(missing_ok=True)
