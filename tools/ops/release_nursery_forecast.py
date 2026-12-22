"""Certify Forecast and occupancy reporting in a copy of Desarrollo."""

import argparse
from datetime import date
import fcntl
import json
import os
from pathlib import Path
import re

from check_nursery_occupancy import CHECKS as OCCUPANCY_CHECKS, verify as verify_occupancy
from release_nursery_review import (
    BACKUP_ROOT, DATABASE, HERE, MODULE, ODOO, PORTAL, PROTECTED_TABLES, TARGET,
    assert_idle, assert_versions, check, deploy, file_hash, get_user, modules, odoo,
)


TABLES = PROTECTED_TABLES + ("step_nursery_plan_stage", "stock_valuation_layer")
CHECKS = {"forecast_menu", "forecast_form", "consolidated_order", "posted_revenue",
          "standard_results", "native_materials", "native_reservation", "purchase_draft"} | OCCUPANCY_CHECKS


def verify(config, database, user, stage, company_id, order_id, *, live):
    source = f"""
from lxml import etree
from odoo import Command, fields

company = env["res.company"].browse({company_id}).exists()
assert company and company.step_nursery_company
users = company.user_ids & env.ref("{MODULE}.group_nursery_operator").users
users &= env.ref("account.group_account_manager").users
reviewer = users.filtered(lambda user: user.active and not user.share)[:1]
assert reviewer, "An existing Accounting and Nursery reviewer is required"
review = env(user=reviewer.id, su=False, context=dict(env.context, allowed_company_ids=company.ids))
menu = review.ref("{MODULE}.menu_nursery_forecast")
planning = review.ref("{MODULE}.menu_nursery_planning")
assert menu.id in review["ir.ui.menu"].load_menus(False)[planning.id]["children"]
forecasts = review[menu.action.res_model]
views = forecasts.get_views(menu.action.views, options={{"action_id": menu.action.id}})["views"]
assert "list" in views
form = etree.fromstring(views["form"]["arch"])
for button in ("action_validate", "action_value", "action_reserve", "action_open_purchase"):
    assert form.xpath("//button[@name=$name]", name=button), button
assert form.xpath("//page[@name='result']") and form.xpath("//page[@name='materials']")

sale = review["sale.order"].browse({order_id}).exists()
assert sale and sale.company_id == company and sale.state == "sale"
existing = forecasts.search([("sale_id", "=", sale.id)], limit=1)
forecast = existing or forecasts.create({{"sale_id": sale.id}})
native = forecast._orders()
assert native

if {live!r}:
    assert forecast._result_rows(native) and forecast._material_rows(native)
    print("NURSERY_FORECAST_LIVE", sale.id, len(native))
else:
    base_revenue = forecast._posted_revenue()
    example = native.filtered(lambda mo: mo.sale_line_id or mo.step_nursery_plan_ids)[:1]
    assert example
    line = example.sale_line_id or example.step_nursery_plan_ids.sale_line_id[:1]
    extra = example.copy({{
        "sale_line_id": line.id, "product_qty": 50, "step_nursery_order": True, "state": "draft",
    }})
    extra.action_confirm()
    assert extra in forecast._orders()
    accounting = review["account.move"]
    native_journal = review["account.journal"].search([
        ("company_id", "=", company.id), ("type", "=", "sale"), ("default_account_id", "!=", False),
    ], limit=1)
    assert native_journal
    journal_values = {{
        "name": "Verificación Forecast", "code": "FQ330",
        "type": "sale", "company_id": company.id, "default_account_id": native_journal.default_account_id.id,
    }}
    if "l10n_latam_use_documents" in review["account.journal"]._fields:
        journal_values["l10n_latam_use_documents"] = False
    journal = review["account.journal"].create(journal_values)
    ledger = {{
        "move_type": "out_invoice", "company_id": company.id, "journal_id": journal.id,
        "currency_id": sale.currency_id.id, "partner_id": sale.partner_invoice_id.id,
        "invoice_date": fields.Date.context_today(sale),
        "invoice_line_ids": [Command.create({{
            "name": line.name, "product_id": line.product_id.id, "account_id": journal.default_account_id.id,
            "price_unit": 2500, "quantity": 1,
            "sale_line_ids": [Command.set(line.ids)], "tax_ids": [Command.clear()],
        }})],
    }}
    invoice = accounting.create(ledger)
    assert sale.currency_id.compare_amounts(forecast._posted_revenue(), base_revenue) == 0
    invoice.action_post()
    assert invoice.state == "posted"
    assert forecast.state == "draft"
    forecast.action_validate()
    assert forecast.state == "validated" and set(forecast.production_ids.ids) == set((native | extra).ids)
    assert sale.currency_id.compare_amounts(forecast.result_ids[0].actual_amount, base_revenue + 2500) == 0
    assert sale.currency_id.compare_amounts(forecast.result_ids[0].standard_amount, sale.amount_untaxed) == 0
    standard_cost_row = forecast.result_ids.filtered(lambda line: line.sequence == 40)
    native_cost = sum(forecast.production_ids.mapped("step_nursery_standard_total"))
    assert company.currency_id.compare_amounts(standard_cost_row.standard_amount, forecast._company_amount(native_cost)) == 0
    forecast.action_value()
    assert forecast.state == "valued" and forecast.material_ids
    forecast.action_reserve()
    first = {{
        (row.product_id.id, row.location_id.id): (row.standard_qty, row.reserved_qty, row.available_qty, row.shortage_qty)
        for row in forecast.material_ids
    }}
    forecast.action_reserve()
    assert first == {{
        (row.product_id.id, row.location_id.id): (row.standard_qty, row.reserved_qty, row.available_qty, row.shortage_qty)
        for row in forecast.material_ids
    }}
    material = forecast.material_ids.filtered(lambda row: row.shortage_qty > row.uom_id.rounding)[:1]
    assert material, "A material with a shortage is needed for the purchase workflow"
    action = material.action_open_purchase()
    assert action["res_model"] == "purchase.order" and action["context"]["default_origin"] == sale.name
    new_order = review["purchase.order"].with_context(action["context"]).default_get(["company_id", "order_line", "origin"])
    product_line, = [values for operation, _, values in new_order["order_line"]
                     if operation == Command.CREATE and values.get("product_id") == material.product_id.id]
    assert product_line["product_qty"] > 0
    forecast.action_validate()
    assert forecast.state == "valued" and forecast.material_ids
    print("NURSERY_FORECAST_VERIFIED", sale.id, len(forecast.production_ids), len(forecast.material_ids))
env.cr.rollback()
"""
    log = stage / ("forecast-live.log" if live else "forecast-copy.log")
    output = odoo(config, database, user, ODOO, log, source)
    marker = "NURSERY_FORECAST_LIVE " if live else "NURSERY_FORECAST_VERIFIED "
    line, = (line for line in output.splitlines() if line.startswith(marker))
    print(line, flush=True)


def verify_sales_program_types(config, database, user, stage, company_id, *, live):
    source = f"""
company = env["res.company"].browse({company_id}).exists()
assert company.step_nursery_company
possible = company.user_ids & env.ref("{MODULE}.group_nursery_manager").users
reviewer = possible.filtered(lambda u: u.active and not u.share)[:1]
assert reviewer
review = env(user=reviewer.id, su=False, context=dict(env.context, allowed_company_ids=company.ids))
programs = review["step.nursery.sales.program"]
season = review["step.temporada"].search([("company_id", "=", company.id), ("name", "=", "T2627")], limit=1)
lettuces = review["step.especie"].search([("company_id", "=", company.id), ("name", "=", "Lechuga")])
assert len(lettuces) >= 1 and season
expected_lettuce = {{"PT001", "PT002", "PT003"}}
for species in lettuces:
    sample = programs.new({{"company_id": company.id, "species_id": species.id, "season_id": season.id,
                            "program_type": "general"}})
    assert expected_lettuce <= set(sample.allowed_product_ids.mapped("default_code"))
    assert not sample.allowed_product_ids.filtered("categ_id.step_nursery_maquila")
    sample.program_type = "maquila"
    assert sample.allowed_product_ids and all(sample.allowed_product_ids.mapped("categ_id.step_nursery_maquila"))
    assert any("lechuga" in p.name.lower() for p in sample.allowed_product_ids)
    assert not expected_lettuce & set(sample.allowed_product_ids.mapped("default_code"))
celery = review["step.especie"].search([("company_id", "=", company.id), ("name", "=", "Apio")], limit=1)
assert celery
sample = programs.new({{"company_id": company.id, "species_id": celery.id, "season_id": season.id,
                        "program_type": "general"}})
assert {{"PT010", "PT011", "PT012"}} <= set(sample.allowed_product_ids.mapped("default_code"))
for code in ("PT010", "PT011", "PT012"):
    product = review["product.product"].search([("default_code", "=", code), ("company_id", "=", company.id)])
    assert len(product) == 1, code
    cycles = sample._compatible_cycles(product)
    assert cycles and cycles.product_id == product, (code, product.ids, cycles.ids, cycles.product_id.ids)
print("NURSERY_PROGRAM_TYPES_VERIFIED", len(lettuces))
env.cr.rollback()
"""
    log = stage / ("sales-program-types-live.log" if live else "sales-program-types-copy.log")
    result = odoo(config, database, user, ODOO, log, source)
    assert "NURSERY_PROGRAM_TYPES_VERIFIED" in result



def verify_program_sale(config, database, user, stage, company_id, order_id, *, live):
    source = f"""
from lxml import etree
company = env["res.company"].browse({company_id}).exists()
reviewers = company.user_ids & env.ref("{MODULE}.group_nursery_manager").users
reviewers &= env.ref("sales_team.group_sale_salesman").users
reviewer = reviewers.filtered(lambda u: u.active and not u.share)[:1]
assert company.step_nursery_company and reviewer
review = env(user=reviewer.id, su=False, context=dict(env.context, allowed_company_ids=company.ids))
sale = review["sale.order"].browse({order_id}).exists()
assert sale and sale.company_id == company and sale.state == "sale"
programs = sale.step_nursery_allowed_program_ids
assert programs and all(program.company_id == company and sale._program_customer_matches(program)
                        and sale._program_products_match(program) for program in programs)
view = etree.fromstring(review["sale.order"].get_view(view_type="form")["arch"])
assert view.xpath("//field[@name='step_nursery_sales_program_id'][@domain]")
assert view.xpath("//field[@name='step_export_sales_program_id'][contains(@invisible, 'step_nursery_company')]")
program_view = etree.fromstring(review["step.nursery.sales.program"].get_view(view_type="form")["arch"])
assert all(program_view.xpath("//field[@name=$name]", name=name) for name in
           ("fulfillment_pct", "fulfilled", "fulfillment_detail", "invoiced_plant_qty", "remaining_plant_qty"))
assert program_view.xpath("//button[@name='action_open_sale_orders']")
program = sale.step_nursery_sales_program_id or programs[:1]
if not {live!r}:
    prices = sale.order_line.mapped("price_unit")
    sale.step_nursery_sales_program_id = program
    assert sale in program._linked_commercial_orders()
    assert sale.order_line.mapped("price_unit") == prices
    assert program.sale_order_count > 0 and program.fulfillment_detail
    for product, quantity, actual, factor, bases in program._product_fulfillment(program._linked_commercial_orders()):
        lines = program.line_ids.filtered(lambda line: line.product_id == product)
        assert abs(quantity * factor - sum(lines.mapped("plant_qty"))) < 0.01
        if bases == {{"trays"}}:
            assert quantity == sum(lines.mapped("tray_qty"))
    assert sale.id in program.action_open_sale_orders()["domain"][0][2]
print("NURSERY_PROGRAM_SALE_VERIFIED", sale.id, len(programs))
env.cr.rollback()
"""
    log = stage / ("sales-program-sale-live.log" if live else "sales-program-sale-copy.log")
    output = odoo(config, database, user, ODOO, log, source)
    assert "NURSERY_PROGRAM_SALE_VERIFIED" in output



def verify_monthly_program(config, database, user, stage, company_id, program_id, *, live):
    source = f"""
from datetime import timedelta
from lxml import etree
company = env["res.company"].browse({company_id}).exists()
reviewer = (company.user_ids & env.ref("{MODULE}.group_nursery_manager").users).filtered(
    lambda u: u.active and not u.share)[:1]
assert company.step_nursery_company and reviewer
review = env(user=reviewer.id, su=False, context=dict(env.context, allowed_company_ids=company.ids))
menu = review.ref("{MODULE}.menu_nursery_sales_program")
assert menu.id in review["ir.ui.menu"]._visible_menu_ids()
program = review["step.nursery.sales.program"].browse({program_id}).exists()
assert program and program.company_id == company and program.line_ids
form = etree.fromstring(review["step.nursery.sales.program"].get_view(view_type="form")["arch"])
assert form.xpath("//button[@name='action_add_product']")
wizards = review["step.nursery.sales.program.generate"]
view = etree.fromstring(wizards.get_view(view_type="form")["arch"])
assert view.xpath("//field[@name='distribution_mode']") and view.xpath("//field[@name='month_week']")
assert view.xpath("//field[@name='tray_qty'][@string='Bandejas por mes']")
assert view.xpath("//field[@name='tray_qty'][@string='Bandejas por semana']")
line = program.line_ids.sorted("week_start")[0]
values = {{"program_id": program.id, "product_id": line.product_id.id, "cycle_id": line.cycle_id.id,
          "distribution_mode": "monthly", "month_week": "1", "tray_qty": line.tray_qty, "price_tray": line.price_tray}}
wizard = wizards.new(values)
expected = []
day = program.date_start
while day <= program.date_end:
    if day.weekday() == 0 and day.day <= 7:
        expected.append(day)
    day += timedelta(days=1)
assert expected and wizard._generation_weeks() == expected
if not {live!r}:
    draft = program.copy({{"line_ids": []}})
    wizard = wizards.create(dict(values, program_id=draft.id))
    wizard.action_generate()
    assert draft.line_ids.sorted("week_start").mapped("week_start") == expected
    assert draft.tray_qty == len(expected) * line.tray_qty
    assert all(item.price_tray == line.price_tray for item in draft.line_ids)
    initial = draft.line_ids
    wizard.action_generate()
    assert draft.line_ids == initial
print("NURSERY_MONTHLY_PROGRAM_VERIFIED", program.id, len(expected))
env.cr.rollback()
"""
    log = stage / ("monthly-program-live.log" if live else "monthly-program-copy.log")
    output = odoo(config, database, user, ODOO, log, source)
    assert "NURSERY_MONTHLY_PROGRAM_VERIFIED" in output


def verify_program_budget(config, database, user, stage, company_id, program_id, *, live):
    source = f"""
from lxml import etree
company = env["res.company"].browse({company_id}).exists()
reviewer = (company.user_ids & env.ref("{MODULE}.group_nursery_manager").users).filtered(
    lambda u: u.active and not u.share and u.has_group("account.group_account_user"))[:1]
assert reviewer and company.step_nursery_company
review = env(user=reviewer.id, su=False, context=dict(env.context, allowed_company_ids=company.ids))
menus = review["ir.ui.menu"].load_menus(False)
keys = ["menu_nursery_sales_program_reports", "menu_nursery_sowing", "menu_nursery_planning_reports"]
parents = [review.ref("{MODULE}." + key) for key in keys]
planning = review.ref("{MODULE}.menu_nursery_planning")
assert menus[planning.id]["children"] == [parent.id for parent in parents]
for key in ("menu_nursery_sales_program", "menu_nursery_sales_program_report",
            "menu_nursery_program_budget", "menu_nursery_program_materials"):
    menu = review.ref("{MODULE}." + key)
    assert menu.id in menus[parents[0].id]["children"]
program = review["step.nursery.sales.program"].browse({program_id}).exists()
assert program and program.company_id == company and program.line_ids
form = etree.fromstring(program.get_view(view_type="form")["arch"])
assert form.xpath("//page[@name='program_budget_result']//field[@name='budget_result']")
assert form.xpath("//page[@name='program_budget_materials']//field[@name='budget_materials']")
assert "Unitario estándar" in program.budget_result
assert "Consumo estándar" in program.budget_materials
assert "Total real" not in program.budget_result
for line in program.line_ids.filtered("tray_qty"):
    materials, stages = line._budget_values()
    assert materials and stages
    assert all(amount == quantity * cost and cost == product.step_export_budget_cost
               for product, location, quantity, cost, amount in materials)
for kind, measure, dimension in (("program_budget", "amount", "concept"),
                                  ("program_materials", "quantity", "material_id")):
    action = review.ref("{MODULE}.action_nursery_" + kind)
    wizard = review[action.res_model].new({{"kind": kind, "season_id": program.season_id.id}})
    rows = wizard._program_rows()
    assert any(row["program_line_id"] in program.line_ids.ids for row in rows)
    pivot = review.ref("{MODULE}.view_nursery_" + kind + "_pivot")
    arch = etree.fromstring(pivot.arch_db)
    assert arch.xpath("//field[@name=$name][@type='measure']", name=measure)
    assert arch.xpath("//field[@name=$name][@type='row']", name=dimension)
    assert arch.xpath("//field[@name='planned_date'][@interval='month']")
    if not {live!r}:
        wizard = review[action.res_model].create({{"kind": kind, "season_id": program.season_id.id}})
        result = wizard.action_open()
        lines = wizard.line_ids.filtered(lambda row: row.program_id == program)
        assert lines and result["views"][0][1] == "pivot"
        totals = lines._read_group([("id", "in", lines.ids)], [], ["tray_qty:sum", "plant_qty:sum"])
        assert totals == [(program.tray_qty, program.plant_qty)]
print("NURSERY_PROGRAM_BUDGET_VERIFIED", program.id)
env.cr.rollback()
"""
    log = stage / ("program-budget-live.log" if live else "program-budget-copy.log")
    output = odoo(config, database, user, ODOO, log, source)
    assert "NURSERY_PROGRAM_BUDGET_VERIFIED" in output


def verify_nursery_location(config, database, user, stage, company_id, slot_id, *, live):
    source = f"""
from lxml import etree
from odoo import Command
from odoo.tools.safe_eval import safe_eval
company = env["res.company"].browse({company_id}).exists()
reviewer = (company.user_ids & env.ref("{MODULE}.group_nursery_manager").users).filtered(
    lambda u: u.active and not u.share and u.has_group("stock.group_stock_manager"))[:1]
assert reviewer and company.step_nursery_company
review = env(user=reviewer.id, su=False, context=dict(env.context, allowed_company_ids=company.ids))
slot = review["step.nursery.slot"].browse({slot_id}).exists()
assert slot and slot.company_id == company and slot.bench_id
plan = slot.plan_id
location = slot.location_id
sector = slot.bench_id
assert sector in location._nursery_sector_children() and sector in slot.available_bench_ids
assert sector.location_id == location
menu = review.ref("{MODULE}.menu_nursery_growing_locations")
assert menu.id in review["ir.ui.menu"]._visible_menu_ids()
listed = review["stock.location"].search(safe_eval(menu.action.domain))
assert location in listed and sector not in listed
master = review.ref("{MODULE}.view_nursery_growing_location_form")
arch = etree.fromstring(location.get_view(view_id=master.id, view_type="form")["arch"])
assert arch.xpath("//page[@name='nursery_sectors']//field[@name='child_ids']")
form = etree.fromstring(plan.get_view(view_type="form")["arch"])
for node in form.xpath("//field[@name='bench_id']"):
    assert "available_bench_ids" in node.get("domain", "")
    assert safe_eval(node.get("options", "{{}}")).get("no_create")
assert len(form.xpath("//field[@name='bench_id']")) == 2
assert plan.production_id
event = review["step.nursery.event"].new({{"production_id": plan.production_id.id}})
assert sector.id in event.available_bench_ids.ids
wizard = review["step.nursery.occupancy"].new({{"location_id": location.id, "bench_id": sector.id,
    "date_from": slot.start_date, "date_to": slot.end_date, "season_id": plan.cycle_id.season_id.id, "period": "month"}})
assert sector.id in wizard.available_bench_ids.ids
if not {live!r}:
    report = review["step.nursery.occupancy"].create({{"location_id": location.id, "bench_id": sector.id,
        "date_from": slot.start_date, "date_to": slot.end_date, "season_id": plan.cycle_id.season_id.id, "period": "month"}})
    result = report.action_open()
    lines = review[result["res_model"]].search(result["domain"])
    assert set(lines.bench_id.ids) == {{sector.id}} and sum(lines.mapped("planned_tray_qty")) >= slot.trays - 0.000001
    original = location.child_ids
    location.write({{"child_ids": [Command.create({{"name": "QA Ubicación única", "usage": "internal",
        "company_id": company.id, "step_nursery_tray_capacity": 1}})]}})
    created = location.child_ids - original
    assert len(created) == 1 and created in location._nursery_sector_children()
    assert created not in review["stock.location"].search(safe_eval(menu.action.domain))
    slot.bench_id = created
    assert slot.bench_id == created and slot.location_id == location
    new_event = review["step.nursery.event"].new({{"production_id": plan.production_id.id}})
    assert created.id in new_event.available_bench_ids.ids
print("NURSERY_LOCATION_VERIFIED", plan.id, slot.id, sector.id)
env.cr.rollback()
"""
    log = stage / ("nursery-location-live.log" if live else "nursery-location-copy.log")
    output = odoo(config, database, user, ODOO, log, source)
    assert "NURSERY_LOCATION_VERIFIED" in output


def verify_meeting(config, database, user, stage, company_id, root, versions):
    prefix = f"EXPECTED={versions!r}\nROOT={str(root)!r}\nCOMPANY_ID={company_id!r}\n"
    for filename, marker in (("verify_monthly_accounting_books.py", "MANAGEMENT_REGISTRY_OK"),
                             ("verify_nursery_meeting.py", "NURSERY_MEETING_OK")):
        log = stage / (filename + ("-live.log" if database == DATABASE else "-copy.log"))
        assert marker in odoo(config, database, user, ODOO, log, prefix + (HERE / filename).read_text())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("qa", "deploy", "verify"))
    parser.add_argument("commit")
    parser.add_argument("--company-id", type=int, required=True)
    parser.add_argument("--order-id", type=int)
    parser.add_argument("--occupancy-only", action="store_true")
    parser.add_argument("--home-review", action="store_true")
    parser.add_argument("--meeting-review", action="store_true", help="Include monthly books and native support follow-up")
    parser.add_argument("--purchase-case", type=int, nargs=2, metavar=("BILLED_PO", "UNBILLED_PO"))
    parser.add_argument("--replace-cancelled-mo", type=int, help="Recover a single unfulfilled nursery sale in Desarrollo")
    parser.add_argument("--greenhouse-review", action="store_true", help="Certify and release the guided route with Nursery")
    parser.add_argument("--sales-program-types", action="store_true")
    parser.add_argument("--sales-program-order-id", type=int)
    parser.add_argument("--sales-program-monthly-id", type=int)
    parser.add_argument("--sales-program-budget-id", type=int)
    parser.add_argument("--nursery-location-slot-id", type=int)
    parser.add_argument("--keep-failed-copy", action="store_true", help="Retain a neutralized failed QA copy for diagnosis only")
    parser.add_argument("--occupancy-case", nargs=3, metavar=("LOCATION_ID", "DATE_FROM", "DATE_TO"))
    args = parser.parse_args()
    if not args.occupancy_only and not args.order_id:
        parser.error("--order-id is required when certifying forecast")
    report_case = None
    if args.occupancy_case:
        location, start, stop = args.occupancy_case
        report_case = (int(location), date.fromisoformat(start).isoformat(), date.fromisoformat(stop).isoformat())
    checks = OCCUPANCY_CHECKS if args.occupancy_only else CHECKS
    if args.greenhouse_review and not args.home_review:
        parser.error("--greenhouse-review requires --home-review")
    if args.meeting_review and not (args.greenhouse_review and args.purchase_case):
        parser.error("--meeting-review requires --greenhouse-review and --purchase-case")
    if args.purchase_case and (min(args.purchase_case) <= 0 or not args.home_review):
        parser.error("--purchase-case requires two purchase IDs and --home-review")
    if args.replace_cancelled_mo is not None and (args.replace_cancelled_mo <= 0 or not args.greenhouse_review):
        parser.error("Recovery needs a positive manufacturing ID and --greenhouse-review")
    if args.home_review:
        from check_nursery_home import CHECKS as HOME_CHECKS, browse_copy, session
        home_checks = HOME_CHECKS | {"nursery_charts", "operational_panel"}
        if args.greenhouse_review:
            home_checks |= {"greenhouse_route", "greenhouse_forms"}
        if args.replace_cancelled_mo:
            home_checks |= {"replacement_form"}
        if args.purchase_case:
            home_checks |= {"purchase_receipt", "purchase_bills"}
        checks = checks | home_checks
    assert os.geteuid() == 0 and re.fullmatch(r"[a-f0-9]{40}", args.commit)
    assert (TARGET["database"], TARGET["role"], TARGET["url"]) == (DATABASE, "qa", PORTAL)
    assert os.path.ismount("/srv/odoo-data")
    validation = BACKUP_ROOT.with_name("nursery-forecast-validation")
    validation.mkdir(mode=0o711, exist_ok=True)
    run_id = "nf" + args.commit[:8]
    stage = validation / ("nursery-dev_" + run_id)
    release_modules = ("step_ecoplantas_greenhouse", MODULE) if args.greenhouse_review else (MODULE,)
    identity = {"company_id": args.company_id, "order_id": args.order_id, "tool_sha256": file_hash(Path(__file__)),
                "occupancy_check_sha256": file_hash(Path(__file__).with_name("check_nursery_occupancy.py")),
                "occupancy_only": args.occupancy_only, "occupancy_case": list(report_case) if report_case else None}

    protected_tables = TABLES
    install_modules = ()
    if args.meeting_review:
        release_modules += ("step_account_monthly_books",)
        install_modules = ("step_helpdesk_followup",)
        protected_tables += ("helpdesk_ticket", "helpdesk_team", "helpdesk_stage")
        checks = checks | {"monthly_books", "invoice_margin", "support_followup"}
        for filename in ("verify_monthly_accounting_books.py", "verify_nursery_meeting.py"):
            identity[filename] = file_hash(HERE / filename)
    expected_snapshot = None
    if args.replace_cancelled_mo:
        from nursery_replacement import reconcile
        identity["replace_cancelled_mo"] = args.replace_cancelled_mo
        identity["replacement_sha256"] = file_hash(Path(__file__).with_name("nursery_replacement.py"))
        checks = checks | {"replacement_margin"}
    if args.sales_program_types:
        from nursery_program_migration import expected_cycle_product_links
        protected_tables += ("step_especie", "step_nursery_sales_program", "step_nursery_sales_program_line")
        expected_snapshot = expected_cycle_product_links
        identity["sales_program_migration"] = file_hash(Path(__file__).with_name("nursery_program_migration.py"))
        checks = checks | {"sales_program_types"}

    if args.sales_program_order_id:
        protected_tables = tuple(dict.fromkeys((*protected_tables, "step_nursery_sales_program", "step_nursery_sales_program_line")))
        identity["sales_program_order_id"] = args.sales_program_order_id
        checks = checks | {"sales_program_sale"}
    if args.sales_program_monthly_id:
        protected_tables = tuple(dict.fromkeys((*protected_tables, "step_nursery_sales_program", "step_nursery_sales_program_line")))
        identity["sales_program_monthly_id"] = args.sales_program_monthly_id
        checks = checks | {"sales_program_monthly"}
    if args.sales_program_budget_id:
        protected_tables = tuple(dict.fromkeys((*protected_tables, "step_nursery_sales_program", "step_nursery_sales_program_line",
                                                 "mrp_bom", "mrp_bom_line", "product_template")))
        identity["sales_program_budget_id"] = args.sales_program_budget_id
        checks = checks | {"sales_program_budget"}
    if args.nursery_location_slot_id:
        protected_tables = tuple(dict.fromkeys((*protected_tables, "stock_location", "step_nursery_plan",
                                                 "step_nursery_slot", "step_nursery_event")))
        identity["nursery_location_slot_id"] = args.nursery_location_slot_id
        checks = checks | {"nursery_location"}
    if args.home_review:
        identity["home_review"] = True
        if args.purchase_case:
            identity["purchase_case"] = args.purchase_case
        identity["greenhouse_review"] = args.greenhouse_review
        identity["home_check_sha256"] = file_hash(Path(__file__).with_name("check_nursery_home.py"))
        identity["home_browser_sha256"] = file_hash(Path(__file__).with_name("check_nursery_home_ui.cjs"))

    with open("/run/lock/steps-environments.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        assert_idle()
        if args.action == "qa":
            installed, desired = assert_versions(DATABASE, HERE.parents[1], release_modules,
                                                  install_modules=install_modules)

            def review(config, database, user, work, _port):
                if args.meeting_review:
                    assert modules(database) == dict(installed, **desired)
                    verify_meeting(config, database, user, work, args.company_id, work / "addons", desired)
                if not args.occupancy_only:
                    verify(config, database, user, work, args.company_id, args.order_id, live=False)
                verify_occupancy(config, database, user, work, args.company_id, live=False, report_case=report_case)
                if args.sales_program_types:
                    verify_sales_program_types(config, database, user, work, args.company_id, live=False)
                if args.sales_program_order_id:
                    verify_program_sale(config, database, user, work, args.company_id, args.sales_program_order_id, live=False)
                if args.sales_program_monthly_id:
                    verify_monthly_program(config, database, user, work, args.company_id, args.sales_program_monthly_id, live=False)
                if args.sales_program_budget_id:
                    verify_program_budget(config, database, user, work, args.company_id, args.sales_program_budget_id, live=False)
                if args.nursery_location_slot_id:
                    verify_nursery_location(config, database, user, work, args.company_id, args.nursery_location_slot_id, live=False)
                evidence = {}
                if args.replace_cancelled_mo:
                    evidence["replacement"] = reconcile(config, database, user, work, args.company_id,
                                                        args.replace_cancelled_mo)
                if args.home_review:
                    browse_copy(config, database, user, work, args.company_id, _port, required=home_checks,
                                replacement=evidence.get("replacement"), purchase_case=args.purchase_case)
                assert modules(DATABASE) == installed
                return {"passed": sorted(checks), "source_modules": installed, **identity, **evidence}

            check(run_id, commit=args.commit, upgrade_modules=release_modules, review=review,
                  install_modules=install_modules,
                  protected_tables=protected_tables, validation_root=validation, expected_snapshot=expected_snapshot,
                  keep_failed_copy=args.keep_failed_copy)
            return

        proof = json.loads((stage / "result.json").read_text())
        assert proof["commit"] == args.commit
        assert all(proof["browser"][key] == value for key, value in identity.items())
        if args.action == "deploy":
            BACKUP_ROOT.mkdir(mode=0o700, exist_ok=True)
            deploy(stage, args.commit, release_modules, protected_tables, review_checks=checks,
                   install_modules=install_modules,
                   backup_root=BACKUP_ROOT, expected_snapshot=expected_snapshot)
        receipt = json.loads((stage / "deployed.json").read_text())
        active = modules(DATABASE)
        assert receipt["commit"] == args.commit
        assert set(receipt["versions"]) == set(release_modules + install_modules)
        assert all(active[name] == version for name, version in receipt["versions"].items())
        config = Path(TARGET["config"])
        user = get_user(TARGET["service"])
        if args.meeting_review:
            verify_meeting(config, DATABASE, user, stage, args.company_id,
                           Path("/opt/steps-managed/releases/development") / args.commit, receipt["versions"])
        if not args.occupancy_only:
            verify(config, DATABASE, user, stage, args.company_id, args.order_id, live=True)
        verify_occupancy(config, DATABASE, user, stage, args.company_id, live=True, report_case=report_case)
        if args.sales_program_types:
            verify_sales_program_types(config, DATABASE, user, stage, args.company_id, live=True)
        if args.sales_program_order_id:
            verify_program_sale(config, DATABASE, user, stage, args.company_id, args.sales_program_order_id, live=True)
        if args.sales_program_monthly_id:
            verify_monthly_program(config, DATABASE, user, stage, args.company_id, args.sales_program_monthly_id, live=True)
        if args.sales_program_budget_id:
            verify_program_budget(config, DATABASE, user, stage, args.company_id, args.sales_program_budget_id, live=True)
        if args.nursery_location_slot_id:
            verify_nursery_location(config, DATABASE, user, stage, args.company_id, args.nursery_location_slot_id, live=True)
        replacement = None
        if args.replace_cancelled_mo:
            replacement = reconcile(config, DATABASE, user, stage, args.company_id, args.replace_cancelled_mo,
                                    expected=proof["browser"]["replacement"]["proof"], verify_only=args.action == "verify")
        if args.home_review:
            session(config, DATABASE, user, stage, args.company_id, replacement=replacement, purchase_case=args.purchase_case)
        print("NURSERY_OCCUPANCY_RELEASE_VERIFIED", receipt["versions"], flush=True)


if __name__ == "__main__":
    main()
