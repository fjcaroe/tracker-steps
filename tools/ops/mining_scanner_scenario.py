"""Seed and exercise the scanner cases in the isolated mining demonstration."""

from odoo.exceptions import UserError


EAN = "2000000000015"
SCANNER_DEMO = "steps_mining_scanner_demo"


def seed_scanner(env, reviewer, transfer):
    company = env.ref("base.main_company")
    business = env(user=reviewer, su=False, context=dict(
        env.context, allowed_company_ids=company.ids, tracking_disable=True,
        mail_create_nosubscribe=True, mail_auto_subscribe_no_notify=True, mail_notify_force_send=False,
    ))
    product = env["product.product"].search([("default_code", "=", "000-T288-01")])
    assert len(product) == 1 and product.barcode in (False, EAN)
    if not product.barcode:
        product.barcode = EAN
    product = product.with_env(business)
    existing = [business.ref(f"{SCANNER_DEMO}.{name}", raise_if_not_found=False)
                for name in ("purchase", "receipt", "dispatch")]
    if any(existing):
        assert all(existing)
        return existing

    types = business["stock.picking.type"]
    dispatch = types.search([("mining_maintenance_dispatch", "=", True), ("company_id", "=", company.id)])
    assert len(dispatch) == 1
    vendor = business.ref("steps_mining_demo.purchase").partner_id
    order = business["purchase.order"].create({
        "partner_id": vendor.id, "partner_ref": "DEMO-T288-LECTOR",
        "picking_type_id": dispatch.warehouse_id.in_type_id.id,
        "order_line": [(0, 0, {"product_id": product.id, "product_qty": 3, "price_unit": 100})],
    })
    order.button_confirm()
    receipt = order.picking_ids
    assert len(receipt) == 1
    receipt.origin = "DEMO T288 LECTOR · Recepción"
    issue = transfer(business["stock.picking"], dispatch, product, 2)
    issue.write({
        "origin": "DEMO T288 LECTOR · Salida al taller",
        "mining_maintenance_request_id": business.ref("steps_mining_demo.request").id,
    })
    issue.action_confirm()
    issue.action_assign()
    assert issue.state == "assigned" and issue.move_ids.quantity == 2
    records = [order, receipt, issue]
    env["ir.model.data"].create([
        {"module": SCANNER_DEMO, "name": name, "model": rec._name, "res_id": rec.id, "noupdate": True}
        for name, rec in zip(("purchase", "receipt", "dispatch"), records, strict=True)
    ])
    return records


def exercise_scanner(env, receipt, issue):
    for picking, quantity in ((receipt, 3), (issue, 2)):
        details = picking.mining_scanner_details()
        line, = details["rows"]
        assert line["barcode"] == EAN and line["counted"] == 0 and line["limit"] == quantity
        before = picking.state
        assert_scan_error(env, lambda: picking.mining_apply_scan(
            details["version"], [[line["id"], quantity + 1]],
        ), "supera")
        result = picking.mining_apply_scan(details["version"], [[line["id"], 1]])
        assert result["rows"][0]["counted"] == 1 and result["rows"][0]["limit"] == quantity
        assert picking.state == before
        assert_scan_error(env, lambda: picking.mining_apply_scan(
            details["version"], [[line["id"], quantity]],
        ), "cambió")
        result = picking.mining_apply_scan(result["version"], [[line["id"], quantity]])
        assert result["rows"][0]["counted"] == quantity
        picking.button_validate()
        assert picking.state == "done" and picking.move_ids.quantity == quantity


def assert_scan_error(env, action, expected):
    try:
        with env.cr.savepoint():
            action()
    except UserError as error:
        assert expected in str(error), str(error)
    else:
        raise AssertionError(f"Se esperaba el rechazo: {expected}")
