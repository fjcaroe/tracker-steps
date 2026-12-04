"""Apply an isolated greenhouse evaluation dataset using native Odoo records."""
from odoo import Command

NS = "steps_nursery_pilot"
LABEL = "[Piloto vivero] "


def load_pilot(env, spec, company_id):
    company = env["res.company"].browse(company_id).exists()
    assert len(company) == 1 and company.name == "EcoPlantas" and company.currency_id.name == "CLP"
    scoped = env(context=dict(env.context, allowed_company_ids=company.ids, tracking_disable=True,
                              mail_create_nosubscribe=True, mail_auto_subscribe_no_notify=True))
    warehouse, = scoped["stock.warehouse"].search([("company_id", "=", company.id)])
    unit = scoped.ref("uom.product_uom_unit")
    records, created = {}, {}

    def keep(key, model, values):
        existing = scoped.ref(NS + "." + key, raise_if_not_found=False)
        if existing:
            assert existing._name == model and existing.exists(), key
            if "company_id" in existing._fields:
                assert existing.company_id == company, key
        else:
            values = dict(values)
            if "company_id" in scoped[model]._fields:
                values["company_id"] = company.id
            existing = scoped[model].create(values)
            scoped["ir.model.data"].create({
                "module": NS, "name": key, "model": model, "res_id": existing.id, "noupdate": True,
            })
            created[model] = created.get(model, 0) + 1
        records[key] = existing.id
        return existing

    partners = {}
    for key, values in spec["partners"].items():
        partner_name, days = values
        fields = {"name": LABEL + partner_name, "is_company": True}
        if days:
            terms = keep(f"term_{days}", "account.payment.term", {
                "name": LABEL + f"{days} días",
                "line_ids": [Command.create({"value": "percent", "value_amount": 100, "nb_days": days})],
            })
            fields["property_payment_term_id"] = terms.id
        partners[key] = keep("partner_" + key, "res.partner", fields)
    category = keep("category", "product.category", {
        "name": LABEL + "Almácigos y materiales", "property_cost_method": "standard",
    })
    route = keep("mto", "stock.route", {
        "name": LABEL + "Fabricar bajo pedido", "product_selectable": True, "sequence": 1,
    })
    outgoing, = scoped.ref("stock.route_warehouse0_mto").with_context(active_test=False).rule_ids.filtered(
        lambda rule: rule.warehouse_id == warehouse and rule.picking_type_id == warehouse.out_type_id
    )
    keep("mto_delivery", "stock.rule", {
        "name": LABEL + "Entregar desde fabricación", "route_id": route.id,
        "action": "pull", "procure_method": "make_to_order", "warehouse_id": warehouse.id,
        "picking_type_id": outgoing.picking_type_id.id, "sequence": 1,
        "location_src_id": outgoing.location_src_id.id, "location_dest_id": outgoing.location_dest_id.id,
        "group_propagation_option": outgoing.group_propagation_option,
    })
    manufacture = scoped.ref("mrp.route_warehouse0_manufacture")
    buy = scoped.ref("purchase_stock.route_warehouse0_buy")
    products = {}

    def product(key, label, code, uom, tracking, routes, cost, price=0, sale=False, purchase=False):
        products[key] = keep("product_" + key, "product.product", {
            "name": LABEL + label, "default_code": "PILV-" + code, "uom_id": uom.id, "uom_po_id": uom.id,
            "categ_id": category.id, "is_storable": True, "tracking": tracking,
            "sale_ok": sale, "purchase_ok": purchase, "standard_price": cost, "list_price": price,
            "invoice_policy": "delivery" if sale else "order", "route_ids": [Command.set(routes.ids)],
            "step_nursery_returnable_tray": key.startswith("tray"),
        })
        return products[key]

    for row in spec["materials"]:
        vendor = partners.get(row.get("vendor"))
        item = product(row["key"], row["name"], row["code"], scoped.ref(row["uom"]),
                       row.get("tracking", "none"), buy if vendor else scoped["stock.route"],
                       row["cost"], purchase=bool(vendor))
        if vendor:
            keep("supplier_" + row["key"], "product.supplierinfo", {
                "partner_id": vendor.id, "product_tmpl_id": item.product_tmpl_id.id,
                "product_id": item.id, "delay": row["delay"], "price": row["cost"],
            })

    locations = {}
    for key, name, capacity in spec["locations"]:
        parent = warehouse.view_location_id if key == "custody" else warehouse.lot_stock_id
        locations[key] = keep("location_" + key, "stock.location", {
            "name": LABEL + name, "location_id": parent.id, "usage": "internal",
            "step_nursery_tray_capacity": capacity,
        })

    calendar = keep("calendar", "resource.calendar", {
        "name": LABEL + "Siembra 8 horas efectivas", "tz": "America/Santiago",
        "attendance_ids": [
            Command.create({"name": "Turno", "dayofweek": str(day), "day_period": period,
                            "hour_from": start, "hour_to": end})
            for day in range(5) for period, start, end in (("morning", 7, 12), ("afternoon", 12.5, 15.5))
        ],
    })
    team = keep("maintenance_team", "maintenance.team", {"name": LABEL + "Mantención de vivero"})
    centers = {}
    for key, code, label, setup, cost in spec["centers"]:
        centers[key] = keep("workcenter_" + key, "mrp.workcenter", {
            "name": LABEL + label, "code": "PILV-" + code, "resource_calendar_id": calendar.id,
            "default_capacity": 1, "costs_hour": cost, "time_start": setup,
            "maintenance_team_id": team.id,
        })
    year = str(spec["season_year"])
    season = keep("season", "step.temporada", {
        "name": LABEL + year, "start_date": year + "-01-01", "end_date": year + "-12-31",
    })
    species = {key: keep("species_" + key, "step.especie", {
        "name": LABEL + label, "type_especie": "hortali", "group_especie": "hortalizas",
    }) for key, label in spec["crops"].items()}
    boms, cycles = {}, {}
    for row in spec["finished"]:
        key = row["key"]
        item = product(key, row["name"], row["code"], unit, "lot", manufacture | route,
                       row["standard_cost"], row["price"], sale=True)
        bom = keep("bom_" + key, "mrp.bom", {
            "code": "PILV-" + row["code"], "product_tmpl_id": item.product_tmpl_id.id,
            "product_id": item.id, "product_qty": 1, "product_uom_id": unit.id, "consumption": "warning",
            "produce_delay": row["lead_days"], "allow_operation_dependencies": True,
        })
        boms[key] = bom
        for component, qty in row["components"].items():
            material = products[component]
            keep(f"bom_{key}_{component}", "mrp.bom.line", {
                "bom_id": bom.id, "product_id": material.id, "product_qty": qty,
                "product_uom_id": material.uom_id.id,
            })
        predecessor = scoped["mrp.routing.workcenter"]
        for index, (center, label, minutes) in enumerate(spec["operations"], start=1):
            predecessor = keep(f"op_{key}_{center}", "mrp.routing.workcenter", {
                "name": label, "bom_id": bom.id, "sequence": index * 10, "workcenter_id": centers[center].id,
                "time_mode": "manual", "time_cycle_manual": minutes,
                "blocked_by_operation_ids": [Command.set(predecessor.ids)],
            })
        cycles[key] = keep("cycle_" + key, "step.nursery.cycle", {
            "name": LABEL + row["name"], "species_id": species[row["crop"]].id, "season_id": season.id,
            "quantity_basis": "trays", "cycle_days": row["lead_days"], "extra_pct": 0,
            "tray_id": products[row["tray"]].id, "cells_per_tray": row["cells"],
            "seeds_per_tray": row["components"][row["seed"]], "chamber_days": row["chamber_days"],
            "growing_days": row["growing_days"],
        })

    orders, plans = {}, {}
    for key, partner, product_key, quantity, due in spec["sales"]:
        item = products[product_key]
        order = keep("sale_" + key, "sale.order", {
            "partner_id": partners[partner].id, "warehouse_id": warehouse.id, "client_order_ref": LABEL + key,
            "commitment_date": due, "origin": LABEL + key,
        })
        line = keep("sol_" + key, "sale.order.line", {
            "order_id": order.id, "product_id": item.id, "product_uom_qty": quantity, "price_unit": item.list_price,
        })
        orders[key] = order.id
        plans[key] = keep("plan_" + key, "step.nursery.plan", {
            "sale_line_id": line.id, "cycle_id": cycles[product_key].id, "bom_id": boms[product_key].id,
            "chamber_id": locations["chamber"].id, "greenhouse_id": locations["north"].id,
        }).id

    sample_sale = scoped["sale.order"].browse(orders["MRP10000"])
    keep("tray_loan", "step.nursery.tray.loan", {
        "partner_id": sample_sale.partner_id.id, "product_id": products["tray200"].id,
        "quantity": 10, "due_date": sample_sale.commitment_date.date(),
        "transfer_type_id": warehouse.int_type_id.id, "origin_id": warehouse.lot_stock_id.id,
        "custody_id": locations["custody"].id,
    })

    for key, partner, product_key, quantity, price in spec["purchases"]:
        order = keep("purchase_" + key, "purchase.order", {
            "partner_id": partners[partner].id, "partner_ref": LABEL + key, "picking_type_id": warehouse.in_type_id.id,
        })
        item = products[product_key]
        keep("pol_" + key, "purchase.order.line", {
            "order_id": order.id, "product_id": item.id, "product_qty": quantity,
            "product_uom": item.uom_po_id.id, "price_unit": price,
        })

    quality_team = keep("quality_team", "quality.alert.team", {"name": LABEL + "Calidad vivero"})
    picking_types = {"receipt": warehouse.in_type_id, "production": warehouse.manu_type_id,
                     "dispatch": warehouse.out_type_id}
    process_checks = [
        ("sowing", "Siembra: densidad, profundidad e identificación del lote", "sow"),
        ("growth", "Desarrollo: uniformidad, vigor y sanidad", "grow"),
        ("selection", "Selección: clasificación y registro de descarte", "quality"),
    ]
    quality_checks = spec["quality"] + [[key, label, "production"] for key, label, _ in process_checks]
    quality_operations = {key: operation for key, _, operation in process_checks} | {"emergence": "chamber"}
    for key, label, stage in quality_checks:
        point = {
            "title": LABEL + label, "team_id": quality_team.id,
            "picking_type_ids": [Command.set(picking_types[stage].ids)],
            "test_type_id": scoped.ref("quality_control.test_type_passfail").id,
            "measure_frequency_type": "all",
        }
        if stage == "production":
            for product_key in boms:
                operation = records[f"op_{product_key}_{quality_operations[key]}"]
                keep(f"quality_{key}_{product_key}", "quality.point", dict(
                    point, product_ids=[Command.set([products[product_key].id])],
                    operation_id=operation, measure_on="operation",
                ))
        else:
            applicable = [product.id for code, product in products.items()
                          if (code.startswith("seed") if stage == "receipt" else code in boms)]
            keep("quality_" + key, "quality.point", dict(
                point, product_ids=[Command.set(applicable)], measure_on="product",
            ))
    for row in spec["maintenance"]:
        key = row["key"]
        center = centers[row["center"]]
        machine = keep("equipment_" + key, "maintenance.equipment", {
            "name": LABEL + row["name"], "maintenance_team_id": team.id, "workcenter_id": center.id,
            "step_nursery_interval_hours": row.get("interval_hours", 0),
        })
        values = {
            "name": LABEL + row["request"], "maintenance_type": row["type"],
            "schedule_date": spec["maintenance_date"], "maintenance_team_id": team.id,
            "description": row["instruction"], "duration": row.get("hours", 1),
        }
        if row.get("block"):
            values.update(maintenance_for="workcenter", workcenter_id=center.id, block_workcenter=True)
        else:
            values.update(maintenance_for="equipment", equipment_id=machine.id)
        if row.get("repeat_days"):
            values.update(recurring_maintenance=True, repeat_interval=row["repeat_days"], repeat_unit="day")
        keep("request_" + key, "maintenance.request", values)

    if "mrp.production.schedule" in scoped:
        if company.manufacturing_period != "day" or company.manufacturing_period_to_display_day != 120:
            company.with_env(scoped).write({"manufacturing_period": "day", "manufacturing_period_to_display_day": 120})
        for key in boms:
            keep("schedule_" + key, "mrp.production.schedule", {
                "product_id": products[key].id, "warehouse_id": warehouse.id, "bom_id": boms[key].id,
                "forecast_target_qty": 0, "min_to_replenish_qty": 500,
            })
    for key in spec.get("reorder_keys", ("seed_lettuce", "substrate", "starter")):
        safety = {"seed_lettuce": 1030000, "substrate": 36000, "starter": 1000}[key]
        keep("reorder_" + key, "stock.warehouse.orderpoint", {
            "warehouse_id": warehouse.id, "location_id": warehouse.lot_stock_id.id,
            "product_id": products[key].id, "product_min_qty": safety, "product_max_qty": safety,
            "trigger": "manual", "route_id": buy.id,
        })
    analytic = scoped["account.analytic.account"]
    analytics_plan = analytic.search([("company_id", "=", company.id)], limit=1).plan_id
    assert analytics_plan, "A company analytic plan is required"
    for code, label in (
        ("100", "Administración"), ("200", "Ventas"), ("300", "Producción"),
        ("310", "Invernadero 1"), ("320", "Invernadero 2"), ("330", "Invernadero 3"),
        ("400", "Calidad"), ("500", "Mantención"), ("600", "Logística"),
    ):
        keep("analytic_" + code, "account.analytic.account", {
            "name": LABEL + label, "code": "PILV-CC" + code, "plan_id": analytics_plan.id,
        })
    reviewer_group = scoped.ref("step_ecoplantas_greenhouse.group_greenhouse")
    reviewers = reviewer_group.users.filtered(lambda user: user.active and not user.share and company in user.company_ids)
    assert reviewers, "Use an existing EcoPlantas reviewer"
    role = scoped.ref("step_nursery_operations.group_nursery_manager")
    reviewers.filtered(lambda user: role not in user.groups_id).write({"groups_id": [Command.link(role.id)]})
    return {"created": created, "records": records, "plans": plans, "sales": orders,
            "warehouse": warehouse.id, "reviewers": reviewers.ids}


def verify_pilot(env, spec, company_id, result):
    company = env["res.company"].browse(company_id)
    report = {}
    for uid in result["reviewers"]:
        business = env(user=uid, su=False, context=dict(env.context, allowed_company_ids=company.ids))
        menus = business["ir.ui.menu"]._visible_menu_ids()
        for menu in ("menu_nursery_root", "menu_nursery_plan", "menu_nursery_slot", "menu_nursery_cycle"):
            assert business.ref("step_nursery_operations." + menu).id in menus, menu
        for model in ("step.nursery.plan", "step.nursery.tray.loan", "mrp.production", "quality.point",
                      "maintenance.request", "sale.order", "purchase.order"):
            assert business[model].get_view(view_type="form")["arch"], model
        for key, expected in (("MRP10000", (10000, 2060000)), ("MRP50000", (50000, 10300000))):
            plan = business["step.nursery.plan"].browse(result["plans"][key])
            data, = plan.web_read({"company_id": {}, "tray_count": {}, "sowing_units": {}})
            assert (data["tray_count"], data["sowing_units"]) == expected
            assert plan.company_id == company
            report[key] = list(expected)
    return report


def exercise_pilot(env, spec, cid, result):
    assert env.cr.dbname.startswith("ECOPLANTAS_DEV_QA_")
    scoped = env(context=dict(env.context, allowed_company_ids=[cid], tracking_disable=True,
                              mail_create_nosubscribe=True))
    lookup = lambda model, key: scoped[model].browse(result["records"][key])
    orders = scoped["sale.order"]
    plans = scoped["step.nursery.plan"]
    proof = {}
    for key, seeds, substrate, water in (
        ("MRP10000", 2060000, 36000, 30000), ("MRP50000", 10300000, 180000, 150000),
    ):
        sale = orders.browse(result["sales"][key])
        plan = plans.browse(result["plans"][key])
        sale.action_confirm()
        plan.action_reserve_capacity()
        plan.action_create_production()
        assert plan.action_create_production()["res_id"] == plan.production_id.id
        production = plan.production_id
        assert production.sale_line_id == sale.order_line
        assert production.product_qty == sale.order_line.product_uom_qty
        by_code = {m.product_id.default_code: m.product_uom_qty for m in production.move_raw_ids}
        for code, target in (("MP001", seeds), ("SUB", substrate), ("AGUA", water)):
            assert abs(by_code["PILV-" + code] - target) < 0.01, by_code
        chamber_slots = plan.slot_ids.filtered(lambda slot: slot.location_id == plan.chamber_id)
        assert sum(chamber_slots.mapped("trays")) == plan.tray_count
        assert not any(plan.slot_ids.mapped("over_capacity"))
        if key == "MRP50000":
            assert len(chamber_slots) >= 3
            # This capacity scenario uses the same stock as the independent
            # 10,000-tray scenario. Release its demand before the physical run.
            production.action_cancel()
        proof[key] = {"seed_units": seeds, "substrate_l": substrate, "water_l": water,
                      "chamber_batches": len(chamber_slots), "native_mo": production.id}
    # Execute automatic procurement for a dedicated input in QA. In the live
    # evaluation all pilot replenishment rules stay manual.
    point = lookup("stock.warehouse.orderpoint", "reorder_starter")
    supplier = point.product_id.seller_ids.partner_id
    point.qty_to_order = 20000
    point.action_replenish_auto()
    demand = scoped["purchase.order.line"].search([
        ("company_id", "=", cid), ("product_id", "=", point.product_id.id),
        ("partner_id", "=", supplier.id), ("order_id.state", "=", "draft"),
    ])
    assert sum(demand.mapped("product_qty")) >= 20000
    proof["replenishment"] = {"native_rfq": True, "grams": sum(demand.mapped("product_qty"))}

    # Native receipts and lot tracing using the customer's purchase example.
    receipt_order = lookup("purchase.order", "purchase_OC5001")
    receipt_order.button_confirm()
    if receipt_order.state == "to approve":
        receipt_order.button_approve()
    receipt, = receipt_order.picking_ids
    move, = receipt.move_ids
    lot = scoped["stock.lot"].create({
        "name": "PILOTO-SEMILLA-QA", "company_id": cid, "product_id": move.product_id.id,
        "step_nursery_seed": True, "step_nursery_sample": 100, "step_nursery_germinated": 95,
    })
    move.quantity = move.product_uom_qty
    move.move_line_ids.lot_id = lot
    move.picked = True
    assert receipt.check_ids, "No se generó el control de recepción de semillas"
    for check in receipt.check_ids:
        check.do_pass()
    receipt.with_context(skip_backorder=True).button_validate()
    assert receipt.state == "done" and lot in receipt.move_line_ids.lot_id
    assert lot.step_nursery_germination_pct == 95
    # Verify a partial return against native warehouse movements and custody quant.
    warehouse = scoped["stock.warehouse"].browse(result["warehouse"])
    tray = lookup("product.product", "product_tray200")
    scoped["stock.quant"]._update_available_quantity(tray, warehouse.lot_stock_id, 10)
    sale = orders.browse(result["sales"]["MRP10000"])
    loan = lookup("step.nursery.tray.loan", "tray_loan")
    loan.action_create_dispatch()
    loan.dispatch_id.action_assign()
    loan.dispatch_id.move_ids.picked = True
    loan.dispatch_id.button_validate()
    wizard = scoped["stock.return.picking"].with_context(**loan.action_return_trays()["context"]).create({})
    wizard.product_return_moves.quantity = 3
    picking = scoped["stock.picking"].browse(wizard.action_create_returns()["res_id"])
    picking.action_assign()
    picking.move_ids.picked = True
    picking.button_validate()
    assert (loan.quantity_out, loan.quantity_returned, loan.quantity_pending) == (10, 3, 7)
    proof["receipt"] = {"quantity": move.quantity, "lot": lot.name}
    proof["custody"] = {"delivered": 10, "returned": 3, "pending": 7}

    outage = lookup("maintenance.request", "request_outage")
    chamber = lookup("mrp.workcenter", "workcenter_chamber")
    block_stage = scoped["maintenance.stage"].search([("create_leaves", "=", True), ("done", "=", False)], limit=1)
    if not block_stage:
        block_stage = scoped["maintenance.stage"].create({"name": "PILOTO-QA", "create_leaves": True})
    outage.write({"stage_id": block_stage.id, "maintenance_for": "workcenter",
                  "workcenter_id": chamber.id, "block_workcenter": True})
    assert outage.leave_ids
    first, _last = chamber._get_first_available_slot(outage.schedule_date, 60)
    assert first >= max(outage.leave_ids.mapped("date_to"))
    sowing_equipment = lookup("maintenance.equipment", "equipment_sow")
    assert sowing_equipment.step_nursery_interval_hours == 250
    sowing_equipment.step_nursery_meter_hours = 249
    assert not sowing_equipment.step_nursery_service_due
    sowing_equipment.step_nursery_meter_hours = 250
    service = sowing_equipment.action_step_nursery_service_request()
    assert service["res_id"] == sowing_equipment.action_step_nursery_service_request()["res_id"]
    proof["maintenance"] = {"center_blocked": True, "production_slot_moved": True, "preventive_hours": 250}

    production = plans.browse(result["plans"]["MRP10000"]).production_id
    if production.state == "draft":
        production.action_confirm()
    raw_lots = {lot.product_id.id: lot}
    for raw in production.move_raw_ids.filtered(lambda item: item.product_id != lot.product_id):
        component = raw.product_id
        component_lot = scoped["stock.lot"]
        if component.tracking == "lot":
            component_lot = scoped["stock.lot"].create({
                "name": "PILOTO-QA-" + component.default_code, "product_id": component.id, "company_id": cid,
            })
            raw_lots[component.id] = component_lot
        scoped["stock.quant"]._update_available_quantity(
            component, production.location_src_id, raw.product_uom_qty, lot_id=component_lot,
        )
    production.action_assign()
    production_lot = scoped["stock.lot"].create({
        "name": "PILOTO-LECHUGA-QA", "company_id": cid, "product_id": production.product_id.id,
    })
    # Shop Floor can also add system checks for lot registration. Verify the
    # specific points configured for this product, independently of those steps.
    product_key, = [key for key, item_id in result["records"].items()
                    if key.startswith("product_") and item_id == production.product_id.id]
    product_key = product_key.removeprefix("product_")
    expected_points = [result["records"][f"quality_{key}_{product_key}"]
                       for key in ("emergence", "sowing", "growth", "selection")]
    checks = scoped["quality.check"].search([
        "|", ("production_id", "=", production.id), ("workorder_id", "in", production.workorder_ids.ids),
    ])
    process_checks = checks.filtered(lambda check: check.point_id.id in expected_points)
    assert sorted(process_checks.point_id.ids) == sorted(expected_points), (
        production.state, production.workorder_ids.ids, production.workorder_ids.quality_point_ids.ids,
        checks.point_id.ids, expected_points,
    )
    for check in process_checks:
        check.do_pass()
    production.lot_producing_id = production_lot
    production.qty_producing = production.product_qty
    production._set_qty_producing()
    for raw in production.move_raw_ids:
        component_lot = raw_lots.get(raw.product_id.id)
        if component_lot:
            quants = scoped["stock.quant"]._gather(raw.product_id, raw.location_id, lot_id=component_lot)
            assert sum(quants.mapped("quantity")) >= raw.product_qty, (raw.product_id.default_code, raw.location_id.id)
            raw.move_line_ids.filtered(lambda line: not line.lot_id).lot_id = component_lot
        raw.picked = True
    for workorder in production.workorder_ids:
        workorder.button_finish()
    production.with_context(skip_backorder=True).button_mark_done()
    assert production.state == "done" and lot in production.move_raw_ids.move_line_ids.lot_id
    output = production.move_finished_ids.filtered(lambda move: move.product_id == production.product_id)
    assert production_lot in output.move_line_ids.lot_id and output.quantity == production.product_qty, (
        production.qty_producing, output.quantity, output.move_line_ids.lot_id.ids,
    )

    shipment = sale.picking_ids.filtered(lambda transfer: transfer.picking_type_id.code == "outgoing")
    shipment.ensure_one()
    shipment.action_assign()
    assert production_lot in shipment.move_line_ids.lot_id, (
        shipment.state, shipment.location_id.id, output.location_dest_id.id, production.id,
        [(move.id, move.state, move.move_dest_ids.ids) for move in output], production.move_dest_ids.ids,
        [(move.id, move.state, move.production_id.id, move.location_id.id, move.location_dest_id.id)
         for move in shipment.move_ids.move_orig_ids],
    )
    assert shipment.check_ids, "No se generó el control de despacho"
    for check in shipment.check_ids:
        check.do_pass()
    shipment.move_ids.picked = True
    shipment.with_context(skip_backorder=True).button_validate()
    assert shipment.state == "done"
    claim = scoped["quality.alert"].create({
        "title": "PILOTO-QA Reclamo 1.500 bandejas", "product_tmpl_id": production.product_id.product_tmpl_id.id,
        "partner_id": sale.partner_id.id, "lot_id": production_lot.id,
        "team_id": result["records"]["quality_team"],
    })
    assert claim.lot_id == production_lot
    failed_lot = scoped["stock.lot"].create({
        "name": "PILOTO-QA-GERMINACION-BAJA", "company_id": cid, "product_id": lot.product_id.id,
        "step_nursery_seed": True, "step_nursery_sample": 100, "step_nursery_germinated": 61,
    })
    scoped["stock.quant"]._update_available_quantity(lot.product_id, production.location_src_id, 1000, lot_id=failed_lot)
    failed = scoped["quality.alert"].create({
        "title": "PILOTO-QA Falla de germinación", "product_tmpl_id": lot.product_id.product_tmpl_id.id,
        "lot_id": failed_lot.id, "team_id": result["records"]["quality_team"],
    })
    loss = scoped["stock.scrap"].create({
        "product_id": lot.product_id.id, "product_uom_id": lot.product_id.uom_id.id,
        "lot_id": failed_lot.id, "scrap_qty": 1000, "location_id": production.location_src_id.id,
        "step_nursery_waste_kind": "abnormal",
    })
    loss.action_validate()
    assert failed.lot_id.step_nursery_germination_pct == 61 and loss.state == "done"
    proof["germination_failure"] = {"percent": 61, "discarded": 1000,
                                     "valuation": -sum(loss.move_ids.stock_valuation_layer_ids.mapped("value"))}
    wizard = scoped["stock.return.picking"].with_context(active_id=shipment.id, active_model="stock.picking",
                                                          active_ids=shipment.ids).create({})
    wizard.product_return_moves.quantity = 1500
    if "to_refund" in wizard.product_return_moves._fields:
        wizard.product_return_moves.to_refund = True
    returned = scoped["stock.picking"].browse(wizard.action_create_returns()["res_id"])
    returned.action_assign()
    returned.move_ids.picked = True
    returned.button_validate()
    assert returned.state == "done" and production_lot in returned.move_line_ids.lot_id
    costs = production._step_nursery_cost_values()
    assert costs["sold"] == 8500 and costs["tray_cost"] > 0
    assert costs["estimated_revenue"] > 0 and costs["sales_order_ids"] == [Command.set(sale.ids)]
    invoice = sale.with_context(raise_if_nothing_to_invoice=True)._create_invoices()
    assert invoice and invoice.state == "draft" and invoice.invoice_origin == sale.name
    bom_cost = scoped["report.mrp.report_bom_structure"]._get_bom_data(
        production.bom_id, warehouse, product=production.product_id, line_qty=production.product_qty, ignore_stock=True,
    )
    assert production.product_id.cost_method == "standard" and bom_cost["prod_cost"] > 0
    assert bom_cost["bom_cost"] > bom_cost["operations_cost"] > 0
    sales_report = scoped["sale.report"].search([
        ("order_reference", "=", f"sale.order,{sale.id}"), ("product_id", "=", production.product_id.id),
    ])
    assert sales_report and sales_report.partner_id == sale.partner_id and sales_report.margin == sale.margin
    proof["cycle"] = {"produced": production.product_qty, "returned": 1500, "delivered_net": costs["sold"],
                      "tray_cost": costs["tray_cost"], "draft_invoice": True, "lot_trace": True,
                      "workorder_quality_checks": len(process_checks.workorder_id),
                      "standard_cost": bom_cost["prod_cost"], "recipe_cost": bom_cost["bom_cost"],
                      "sales_margin_report": True}
    return proof
