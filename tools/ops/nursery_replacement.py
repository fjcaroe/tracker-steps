"""Guarded recovery of a single cancelled nursery MO, only as part of Desarrollo QA."""

import inspect
import json


def replace_cancelled(env, company_id, cancelled_id, expected=None, verify_only=False):
    from datetime import date, timedelta
    from odoo import fields

    if not __debug__:
        raise RuntimeError("Recovery requires validation")
    original = env["mrp.production"].browse(cancelled_id).exists()
    original.ensure_one()
    company = original.company_id
    assert company.id == company_id and company.step_nursery_company
    source = original.sale_line_id | original.move_dest_ids.sale_line_id | original.step_nursery_plan_ids.sale_line_id
    source.ensure_one()
    order = source.order_id
    program = order.step_nursery_sales_program_id
    week = program.line_ids.ensure_one()
    for rec in (order, source, original, program, week, original.bom_id):
        env.cr.execute(f'SELECT id FROM "{rec._table}" WHERE id = %s FOR UPDATE NOWAIT', [rec.id])
        assert env.cr.fetchone()
    reviewer = program.user_id
    assert reviewer.active and not reviewer.share and company in reviewer.company_ids
    review = env(user=reviewer.id, su=False, context=dict(
        env.context, allowed_company_ids=company.ids, active_test=True, tz="America/Santiago",
        lang="es_CL", tracking_disable=True, mail_create_nosubscribe=True, mail_create_nolog=True,
    ))
    assert review.user.has_group("step_nursery_operations.group_nursery_manager")
    assert review.user.has_group("mrp.group_mrp_manager")
    line = source.with_env(review)
    old = original.with_env(review)
    order = line.order_id
    program = order.step_nursery_sales_program_id
    week = program.line_ids.ensure_one()
    cycle = week.cycle_id
    money = company.currency_id
    assert order.state == "sale" and order.order_line == line and not order.commitment_date
    assert order.company_id == program.company_id == company and order.currency_id == program.currency_id == money
    assert program.state == "current" and not program.generic and program.sale_order_ids == order
    assert program.partner_id == order.partner_id and program.warehouse_id == order.warehouse_id
    assert not (order.step_nursery_generic_order or line.step_nursery_use_generic_stock
                or line.step_nursery_generic_allocated_qty or line.qty_delivered or line.qty_invoiced)
    assert old.state == "cancel" and not old.qty_producing and not old.qty_produced
    assert all(m.state == "cancel" and not m.quantity and not m.picked
               for m in old.move_raw_ids | old.move_finished_ids)
    assert all(w.state == "cancel" and not w.duration for w in old.workorder_ids)
    assert old.origin == order.name and old.picking_type_id == order.warehouse_id.manu_type_id
    assert old.bom_id.active and old.bom_id.company_id == company and old.bom_id.type == "normal"
    assert week.product_id == cycle.product_id == line.product_id == old.product_id
    assert line.product_uom == old.product_uom_id == review.ref("uom.product_uom_unit")
    assert cycle.quantity_basis == "trays" and week.tray_qty == line.product_uom_qty == old.product_qty > 0
    assert line.price_subtotal > 0 and not money.compare_amounts(week.amount_currency, line.price_subtotal)
    assert not week.plan_ids

    def deliveries():
        return [(m.id, m.state, m.product_uom_qty, m.quantity, m.picking_id.id) for m in line.move_ids]

    shipping = deliveries()
    assert shipping and all(row[1] == "confirmed" and not row[3] for row in shipping)
    plans = review["step.nursery.plan"]
    promised = plans.new({"program_line_id": week.id})._program_delivery()
    start = fields.Datetime.context_timestamp(line, order.date_order).date().replace(day=1)
    end = date(week.week_start.year, 12, 31)
    panel = review["step.nursery.operational.panel"]
    before = panel.get_executive_overview(start, end)

    def linked():
        return env["mrp.production"].search([
            ("company_id", "=", company.id), ("state", "!=", "cancel"), "|", "|", "|",
            ("origin", "=", order.name), ("sale_line_id", "=", line.id),
            ("move_dest_ids.sale_line_id", "=", line.id), ("step_nursery_plan_ids.sale_line_id", "=", line.id),
        ])

    assert not env["step.nursery.plan"].search_count([("sale_line_id", "=", line.id)])
    # Use the sale's native MO link. A sowing schedule is a separate decision:
    # cycle stages may belong to several recipes and must never be reassigned here.
    assert week._budget_recipe() == old.bom_id
    mo = linked().with_env(review)
    if not mo:
        assert not verify_only and before["unplanned"] == 1 and not before["ambiguous"]
        mo = review["mrp.production"].create({
            "company_id": company.id, "product_id": line.product_id.id,
            "product_qty": line.product_uom_qty, "product_uom_id": line.product_uom.id,
            "sale_line_id": line.id, "origin": order.name, "bom_id": old.bom_id.id,
            "picking_type_id": old.picking_type_id.id, "date_deadline": promised,
            "date_start": promised - timedelta(days=cycle.cycle_days),
        })
        env.flush_all()
        env.invalidate_all()
    mo.ensure_one()
    assert mo.date_deadline == promised and mo.step_nursery_standard_trays == week.tray_qty
    assert linked() == mo and mo.sale_line_id == line and mo.bom_id == old.bom_id
    assert order.mrp_production_ids.filtered(lambda item: item.state != "cancel") == mo
    assert mo.state == "draft" and mo.step_is_nursery_manufacturing and mo.origin == order.name
    assert mo.product_id == line.product_id and mo.product_qty == line.product_uom_qty
    assert mo.company_id == company and mo.picking_type_id == old.picking_type_id
    assert mo.move_raw_ids and mo.workorder_ids
    assert all(m.state == "draft" and not m.picked and not m.move_line_ids
               for m in mo.move_raw_ids | mo.move_finished_ids)
    assert old.state == "cancel" and deliveries() == shipping
    materials = sum(mo.move_raw_ids.mapped("step_nursery_standard_component_total"))
    labor = sum(mo.workorder_ids.mapped("step_nursery_standard_stage_total"))
    budget_materials, budget_stages = week._budget_values()
    assert not money.compare_amounts(labor, sum(row[-1] for row in budget_stages))
    assert not money.compare_amounts(materials, sum(row[-1] for row in budget_materials))
    detail = panel._executive_totals(start, end, [line.id])["amounts"]
    assert detail["lines"] == 1 and not detail["unplanned"] and detail["budget"] > 0
    assert not money.compare_amounts(detail["budget"], materials + labor)
    after = panel.get_executive_overview(start, end)
    a, b = after["amounts"], before["amounts"]
    assert not after["unplanned"] and not after["ambiguous"] and a["lines"] == b["lines"]
    assert all(a[key] == b[key] for key in ("sales", "invoiced", "actual"))
    assert not money.compare_amounts(a["budget"], b["budget"] + b["unplanned"] * detail["budget"])
    assert not money.compare_amounts(a["margin"], a["sales"] - a["budget"])
    proof = dict(order=order.id, line=line.id, cancelled=old.id, recipe=old.bom_id.id, product=line.product_id.id,
                 program=program.id, week=week.id, cycle=cycle.id, trays=mo.product_qty, delivery=str(promised),
                 date_from=str(start), date_to=str(end), materials=materials, operations=labor, amounts=a,
                 subtotal=line.price_subtotal, margin=after["margin"], margin_pct=after["margin_pct"])
    if expected is not None:
        assert proof == expected, "The recovery differs from the tested copy"
    return dict(proof=proof, production=mo.id, name=mo.name)


def reconcile(config, database, user, stage, company_id, cancelled_id, *, expected=None, verify_only=False):
    from release_nursery_review import DATABASE, ODOO, odoo

    live = database == DATABASE
    if not __debug__ or not (live and expected or not live and database.startswith("ECOPLANTAS_DEV_QA_nf")):
        raise ValueError("Requires a neutralized copy or its proof for Desarrollo")
    code = "import json\n" + inspect.getsource(replace_cancelled) + f"""
assert env.cr.dbname == {database!r}
result = replace_cancelled(env, {company_id}, {cancelled_id}, {expected!r}, {verify_only})
assert replace_cancelled(env, {company_id}, {cancelled_id}, result["proof"], True) == result
print("NURSERY_RECONCILED", json.dumps(result))
env.cr.{"rollback" if verify_only else "commit"}()
"""
    log = stage / ("replacement-live.log" if live else "replacement-qa.log")
    result = odoo(config, database, user, ODOO, log, code)
    return json.loads(next(row.split(" ", 1)[1] for row in result.splitlines() if row.startswith("NURSERY_RECONCILED ")))
