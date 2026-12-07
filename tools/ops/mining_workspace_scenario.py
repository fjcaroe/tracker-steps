"""Create an identified set of fictitious native records inside the T288 demo."""

from odoo import Command
from odoo.exceptions import UserError


DEMO = "steps_mining_demo"


def seed_workspace(env, reviewer, transfer, complete, exercise):
    company = env.ref("base.main_company")
    context = dict(
        env.context, allowed_company_ids=company.ids, mail_create_nosubscribe=True,
        mail_auto_subscribe_no_notify=True, mail_notify_force_send=False, tracking_disable=True,
    )
    business = env(user=reviewer, su=False, context=context)
    types = business["stock.picking.type"]
    quarantine = types.search([("mining_quarantine_receipt", "=", True), ("company_id", "=", company.id)])
    dispatch = types.search([("mining_maintenance_dispatch", "=", True), ("company_id", "=", company.id)])
    assert len(quarantine) == len(dispatch) == 1
    product = business["product.product"].search([("default_code", "=", "000-T288-01")])
    vendor = business["res.partner"].search([("name", "=", "Proveedor ficticio T288")])
    equipment = business["maintenance.equipment"].search([("name", "=", "Equipo piloto DEMO-01")])
    assert len(product) == len(vendor) == len(equipment) == 1

    records = ("purchase", "receipt", "quarantine", "request", "dispatch")
    saved = [business.ref(f"{DEMO}.{name}", raise_if_not_found=False) for name in records]
    expect = business["stock.quant"]._get_available_quantity(product, dispatch.default_location_dest_id)
    if not any(saved):
        assert not env["ir.model.data"].search_count([("module", "=", DEMO)])
        order = business["purchase.order"].create({
            "partner_id": vendor.id,
            "partner_ref": "DEMO-T288-COMPRA-001",
            "picking_type_id": dispatch.warehouse_id.in_type_id.id,
            "order_line": [Command.create({"product_id": product.id, "product_qty": 10, "price_unit": 100})],
        })
        order.button_confirm()
        receipt = order.picking_ids
        complete(receipt, 10)

        held = transfer(business["stock.picking"], quarantine, product, 2)
        held.origin = "DEMO-T288-GUIA-002"
        if exercise:
            assert_rejected(env, lambda: complete(held, 2), "motivo de cuarentena")
        held.mining_quarantine_reason = "DEMO: dos filtros de una entrega distinta llegaron con embalaje dañado."
        complete(held, 2)

        request = business["maintenance.request"].create({
            "name": "DEMO T288 — Cambio de filtro del equipo DEMO-01",
            "equipment_id": equipment.id,
            "owner_user_id": reviewer.id,
            "company_id": company.id,
            "description": "<p>Ejemplo ficticio. Revisar filtro en el taller y registrar el repuesto solicitado.</p>",
        })
        issue = transfer(business["stock.picking"], dispatch, product, 1)
        issue.origin = order.name
        if exercise:
            assert_rejected(env, lambda: complete(issue, 1), "misma compañía")

            def dispatch_from_quarantine():
                blocked = transfer(business["stock.picking"], dispatch, product, 1)
                blocked.write({
                    "location_id": quarantine.default_location_dest_id.id,
                    "mining_maintenance_request_id": request.id,
                })
                blocked.move_ids.location_id = quarantine.default_location_dest_id
                complete(blocked, 1)

            assert_rejected(env, dispatch_from_quarantine, "no puede despacharse")
        issue.mining_maintenance_request_id = request
        complete(issue, 1)
        saved = [order, receipt, held, request, issue]
        env["ir.model.data"].create([
            {"module": DEMO, "name": name, "model": rec._name, "res_id": rec.id, "noupdate": True}
            for name, rec in zip(records, saved, strict=True)
        ])
        assert business["stock.quant"]._get_available_quantity(product, dispatch.default_location_dest_id) == expect + 1

    assert all(saved), "El conjunto DEMO se modificó parcialmente"
    order, receipt, held, request, issue = saved
    assert order.partner_ref == "DEMO-T288-COMPRA-001" and receipt in order.picking_ids
    assert receipt.state == held.state == issue.state == "done"
    assert held.mining_quarantine_reason and held.location_dest_id == quarantine.default_location_dest_id
    assert issue in request.mining_dispatch_ids and request.equipment_id == equipment
    return {name: rec.id for name, rec in zip(records, saved, strict=True)}


def assert_rejected(env, action, expected):
    try:
        with env.cr.savepoint():
            action()
    except UserError as error:
        assert expected in str(error), str(error)
    else:
        raise AssertionError(f"Se esperaba el rechazo: {expected}")
