"""Seed the isolated T288 instance and exercise native records in its copy."""
import json

from odoo.exceptions import UserError


def seed(env, base_url):
    company = env.ref("base.main_company")
    company.name = "Prototipo minero T288"
    admin = env.ref("base.user_admin")
    admin.write({
        "lang": "es_CL", "tz": "America/Santiago",
        "groups_id": [(4, env.ref("stock.group_stock_multi_locations").id)],
    })
    warehouse = env["stock.warehouse"].search([("company_id", "=", company.id)], limit=1)
    warehouse.name = "Bodega piloto"
    location = env["stock.location"]
    quarantine, workshop = location.create([
        {"name": name, "usage": "internal", "location_id": warehouse.view_location_id.id,
         "company_id": company.id}
        for name in ("Cuarentena", "Taller")
    ])
    env["stock.picking.type"].create({
        "name": "Salida a mantención", "code": "internal", "sequence_code": "MAN",
        "warehouse_id": warehouse.id,
        "default_location_src_id": warehouse.lot_stock_id.id,
        "default_location_dest_id": workshop.id,
        "mining_maintenance_dispatch": True,
    })
    env["stock.picking.type"].create({
        "name": "Ingreso a cuarentena", "code": "incoming", "sequence_code": "CUA",
        "warehouse_id": warehouse.id,
        "default_location_src_id": env.ref("stock.stock_location_suppliers").id,
        "default_location_dest_id": quarantine.id,
        "mining_quarantine_receipt": True,
    })
    env["maintenance.equipment"].create({"name": "Equipo piloto DEMO-01", "company_id": company.id})
    env["product.product"].create({
        "name": "Filtro piloto", "default_code": "000-T288-01",
        "is_storable": True, "standard_price": 100, "company_id": company.id,
    })
    env["res.partner"].create({"name": "Proveedor ficticio T288", "company_id": company.id})
    env["ir.cron"].search([("active", "=", True)]).active = False
    env["ir.mail_server"].search([("active", "=", True)]).active = False
    params = env["ir.config_parameter"]
    params.set_param("web.base.url", base_url)
    params.set_param("web.base.url.freeze", "True")
    env.cr.commit()
    print("T288_SEEDED")


def verify(env, exercise):
    from odoo.tools import config

    previous = config["test_enable"]
    config["test_enable"] = True
    try:
        from odoo.tests import Form
    finally:
        config["test_enable"] = previous

    company = env.ref("base.main_company")
    admin = env.ref("base.user_admin")
    business = env(user=admin, su=False, context=dict(env.context, allowed_company_ids=company.ids))
    picking = business["stock.picking"]
    purchase = business["purchase.order"]
    requests = business["maintenance.request"]
    kinds = business["stock.picking.type"]
    dispatch = kinds.search([("mining_maintenance_dispatch", "=", True)])
    quarantine = kinds.search([("sequence_code", "=", "CUA")])
    assert dispatch and quarantine
    assert not quarantine.default_location_dest_id.parent_path.startswith(
        dispatch.default_location_src_id.parent_path
    )
    assert not purchase.search_count([]) and not picking.search_count([]) and not requests.search_count([])
    assert not env["ir.cron"].search_count([("active", "=", True)])
    assert not env["ir.mail_server"].search_count([("active", "=", True)])
    assert not env["mail.mail"].search_count([])
    assert env.ref("stock.menu_stock_root").id in business["ir.ui.menu"]._visible_menu_ids()
    for model, kind in ((picking, dispatch), (picking, quarantine)):
        form = Form(model.with_context(default_picking_type_id=kind.id))
        assert form.picking_type_id == kind
    Form(purchase)
    Form(requests)
    if exercise:
        vendor = business["res.partner"].search([("name", "=", "Proveedor ficticio T288")])
        product = business["product.product"].search([("default_code", "=", "000-T288-01")])
        equipment = business["maintenance.equipment"].search([("name", "=", "Equipo piloto DEMO-01")])
        order = Form(purchase)
        order.partner_id = vendor
        with order.order_line.new() as line:
            line.product_id = product
            line.product_qty = 5
            line.price_unit = 100
        order = order.save()
        order.button_confirm()
        complete(order.picking_ids, 5)
        held = transfer(picking, quarantine, product, 2)
        held.mining_quarantine_reason = "Embalaje dañado (prueba)"
        complete(held, 2)
        request = Form(requests)
        request.name = "Cambio de filtro DEMO-01"
        request.equipment_id = equipment
        request = request.save()
        issue = transfer(picking, dispatch, product, 1)
        issue.move_ids.write({"quantity": 1, "picked": True})
        try:
            with env.cr.savepoint():
                issue.with_context(skip_backorder=True).button_validate()
        except UserError as error:
            assert "misma compañía" in str(error), str(error)
        else:
            raise AssertionError("La salida sin solicitud quedó validada")
        issue.mining_maintenance_request_id = request
        complete(issue, 1)
        assert issue.mining_maintenance_request_id.equipment_id == equipment
        quant = business["stock.quant"]
        assert quant._get_available_quantity(product, dispatch.default_location_src_id) == 4
        assert quant._get_available_quantity(product, quarantine.default_location_dest_id) == 2
        assert quant._get_available_quantity(product, dispatch.default_location_dest_id) == 1
    env.cr.rollback()
    version = env["ir.module.module"].search([("name", "=", "step_mining_logistics")]).latest_version
    print("T288_VERIFIED " + json.dumps({"copy_flow": exercise, "forms": 4, "version": version}))


def transfer(picking, operation, product, qty):
    source = operation.default_location_src_id.id
    destination = operation.default_location_dest_id.id
    move = {
        "name": product.display_name, "product_id": product.id, "product_uom": product.uom_id.id,
        "product_uom_qty": qty, "location_id": source, "location_dest_id": destination,
    }
    return picking.create({
        "picking_type_id": operation.id, "location_id": source, "location_dest_id": destination,
        "move_ids": [(0, 0, move)],
    })


def complete(picking, qty):
    if picking.state == "draft":
        picking.action_confirm()
    picking.move_ids.write({"quantity": qty, "picked": True})
    picking.with_context(skip_backorder=True).button_validate()
    assert picking.state == "done"
