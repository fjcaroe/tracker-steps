"""Check nursery occupancy against native operations in a Desarrollo copy."""

from release_nursery_review import MODULE, ODOO, odoo

CHECKS = {"occupancy_menus", "occupancy_sources", "weekly_capacity", "monthly_capacity",
          "occupancy_group_totals", "occupancy_public_read_group", "planned_occupancy_source"}


def verify(config, database, user, stage, company_id, *, live, report_case=None):
    source = f"""
from datetime import timedelta
from lxml import etree
from odoo import fields
from odoo.addons.step_nursery_operations.occupancy_report import _OCCUPANCY_BUILD

company = env["res.company"].browse({company_id}).exists()
operators = company.user_ids & env.ref("{MODULE}.group_nursery_operator").users
operators &= env.ref("mrp.group_mrp_manager").users
reviewer = operators.filtered(lambda user: user.active and not user.share)[:1]
assert company.step_nursery_company and reviewer
review = env(user=reviewer.id, su=False, context=dict(env.context, allowed_company_ids=company.ids,
                                                      tz="America/Santiago"))
menus = review["ir.ui.menu"].load_menus(False)
parent = review.ref("{MODULE}.menu_nursery_planning_reports")
for suffix in ("occupancy", "occupancy_compare"):
    menu = review.ref("{MODULE}.menu_nursery_" + suffix)
    assert menu.id in menus[parent.id]["children"]
    assert menu.action.res_model == "step.nursery.occupancy"
    view = review[menu.action.res_model].get_view(view_id=menu.action.view_id.id, view_type="form")["arch"]
    assert etree.fromstring(view).xpath("//button[@name='action_open']")

plans = review["step.nursery.plan"]
plan = plans.search([("company_id", "=", company.id), ("greenhouse_id", "!=", False),
                     ("production_id", "!=", False), ("sale_line_id.order_id.state", "=", "sale")], limit=1)
assert plan and plan.greenhouse_id.step_nursery_tray_capacity
lines = review["step.nursery.occupancy.line"]
now = fields.Datetime.now()
today = fields.Date.context_today(plan, now)
wizard = review["step.nursery.occupancy"].create({{
    "location_id": plan.greenhouse_id.id, "date_from": today, "date_to": today,
}})
weekly_capacity = plan.greenhouse_id.step_nursery_tray_capacity * 7
monthly_capacity = plan.greenhouse_id.step_nursery_tray_capacity * 30
weekly = wizard.action_open()
assert weekly["views"][0][1] == "list"
base, = lines._read_group(weekly["domain"], aggregates=["tray_qty:sum", "capacity_qty:sum"])
assert base[1] == weekly_capacity

if not {live!r}:
    workorders = plan.production_id.workorder_ids.filtered(
        lambda workorder: workorder.state != "cancel" and workorder.operation_id
    )
    assert workorders
    workorder = workorders.filtered(lambda order: order.step_nursery_kpi_stage == "grow")[:1] or workorders[0]
    workorder.operation_id.step_nursery_kpi_stage = "grow"
    loss = review["mrp.workcenter.productivity.loss"].search([("loss_type", "=", "productive")], limit=1)
    tray = plan.cycle_id.tray_id
    assert loss and tray.step_nursery_returnable_tray
    review["mrp.workcenter.productivity"].create({{
        "workcenter_id": workorder.workcenter_id.id, "workorder_id": workorder.id,
        "loss_id": loss.id, "user_id": reviewer.id, "date_start": now - timedelta(minutes=10),
        "date_end": now, "step_nursery_tray_product_id": tray.id, "step_nursery_tray_qty": 6,
        "description": "Verificación ocupación",
    }})
    assert workorder.step_nursery_kpi_stage == "grow"
    weekly = wizard.action_open()
    updated, = lines._read_group(weekly["domain"], aggregates=["tray_qty:sum", "capacity_qty:sum"])
    assert updated == (base[0] + 6, weekly_capacity)
    assert wizard.line_ids.filtered(
        lambda row: row.line_kind == "detail" and row.partner_id == plan.partner_id
        and row.species_id == plan.cycle_id.species_id and row.location_id == plan.greenhouse_id
    )
    comparative = wizard.with_context(nursery_comparative=True).action_open()
    detail = wizard.line_ids.filtered(lambda row: row.line_kind == "detail")[:1]
    other_partner = review["res.partner"].search([("id", "!=", detail.partner_id.id)], limit=1)
    lines.with_context(nursery_occupancy_build=_OCCUPANCY_BUILD).create({{
        "wizard_id": wizard.id, "line_kind": "detail", "period_date": detail.period_date,
        "location_id": detail.location_id.id, "partner_id": other_partner.id,
        "species_id": detail.species_id.id, "tray_qty": 4, "capacity_qty": weekly_capacity,
    }})
    comparison, = lines._read_group(comparative["domain"], aggregates=["tray_qty:sum", "capacity_qty:sum"])
    assert comparison == (base[0] + 10, weekly_capacity), comparison
    groups = lines._read_group(comparative["domain"], groupby=["partner_id", "period_date:day"],
                              aggregates=["tray_qty:sum", "capacity_qty:sum"])
    assert sum(row[2] for row in groups) == base[0] + 10
    assert all(row[3] == weekly_capacity for row in groups)
    public, = lines.read_group(comparative["domain"], ["tray_qty:sum", "capacity_qty:sum"], [], lazy=False)
    assert (public["tray_qty"], public["capacity_qty"]) == comparison
    public_groups = lines.read_group(comparative["domain"], ["tray_qty:sum", "capacity_qty:sum"],
                                    ["partner_id", "period_date:day"], lazy=False)
    assert sum(row["tray_qty"] for row in public_groups) == sum(row[2] for row in groups)
    assert all(row["capacity_qty"] == weekly_capacity for row in public_groups)

wizard.period = "month"
comparative = wizard.with_context(nursery_comparative=True).action_open()
assert comparative["views"][0][1] == "pivot"
total, = lines._read_group(comparative["domain"], aggregates=["tray_qty:sum", "capacity_qty:sum"])
assert total[1] == monthly_capacity
assert total[0] >= (0 if {live!r} else 6)
public, = lines.read_group(comparative["domain"], ["tray_qty:sum", "capacity_qty:sum"], [], lazy=False)
assert (public["tray_qty"], public["capacity_qty"]) == total
if {report_case!r}:
    location_id, start, stop = {report_case!r} or (0, '', '')
    location = review["stock.location"].browse(location_id).exists()
    assert location.company_id == company and location.step_nursery_tray_capacity
    selected = review["step.nursery.occupancy"].with_context(nursery_comparative=True).create({{
        "period": "month", "location_id": location.id, "date_from": start, "date_to": stop,
    }})
    result = selected.action_open()
    assert result["views"][0][1] == "pivot" and result["views"][1][1] == "list"
    pivot = etree.fromstring(lines.get_view(view_id=result["views"][0][0], view_type="pivot")["arch"])
    listing = etree.fromstring(lines.get_view(view_id=result["views"][1][0], view_type="list")["arch"])
    for view in (pivot, listing):
        assert view.xpath("//field[@name='capacity_qty']")
        assert view.xpath("//field[@name='planned_tray_qty']")
    measures = ["tray_qty:sum", "planned_tray_qty:sum", "capacity_qty:sum"]
    native, = lines._read_group(result["domain"], aggregates=measures)
    remains = selected._dates()[0]
    first, last = remains[0], fields.Date.end_of(remains[-1], "month")
    slots = review["step.nursery.slot"].search([
        ("company_id", "=", company.id), ("location_id", "=", location.id),
        ("plan_id.order_state", "=", "sale"), ("plan_id.production_id", "!=", False),
        ("plan_id.production_id.state", "!=", "cancel"), ("start_date", "<=", last), ("end_date", ">=", first),
    ])
    dates = [first + timedelta(days=i) for i in range((last - first).days + 1)]
    expected = sum(slot.trays for day in dates for slot in slots if slot.start_date <= day <= slot.end_date)
    assert native[1] == expected
    for groupby in ([], ["location_id"], ["period_date:day"], ["location_id", "period_date:day"]):
        rows = lines.read_group(result["domain"], measures, groupby, lazy=False)
        assert rows and sum(row["tray_qty"] for row in rows) == native[0]
        assert sum(row["planned_tray_qty"] for row in rows) == expected
        assert sum(row["capacity_qty"] for row in rows) == native[2]
    assert native[2] == location.step_nursery_tray_capacity * 30 * len(remains)
    summary = selected.with_context(nursery_comparative=False).action_open()
    summary_total, = lines._read_group(summary["domain"], aggregates=measures)
    assert summary_total == native
    print("NURSERY_OCCUPANCY_PLANNED_OK", expected)
    print("NURSERY_OCCUPANCY_PUBLIC_REPORT_OK")
print("NURSERY_OCCUPANCY_VERIFIED", plan.greenhouse_id.id, weekly_capacity, monthly_capacity)
env.cr.rollback()
"""
    log = stage / ("occupancy-live.log" if live else "occupancy-copy.log")
    output = odoo(config, database, user, ODOO, log, source)
    marker, = (line for line in output.splitlines() if line.startswith("NURSERY_OCCUPANCY_VERIFIED "))
    print(marker, flush=True)
    if report_case:
        assert "NURSERY_OCCUPANCY_PUBLIC_REPORT_OK" in output
        planned, = (line for line in output.splitlines() if line.startswith("NURSERY_OCCUPANCY_PLANNED_OK "))
        print(planned, flush=True)
        print("NURSERY_OCCUPANCY_PUBLIC_REPORT_OK", flush=True)
