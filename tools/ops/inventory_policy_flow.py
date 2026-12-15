"""Verify native inventory policy views and exercise replenishment only in a copy."""
import json
from lxml import etree
from odoo import Command
from odoo.exceptions import AccessError

assert not EXERCISE or env.cr.dbname.startswith('ECOPLANTAS_DEV_QA_ip')
company = env['res.company'].browse(1).exists()
reviewer = env['res.users'].browse(6).exists()
assert company and reviewer.active and not reviewer.share and company in reviewer.company_ids
assert reviewer.has_group('stock.group_stock_manager')
auth = env(user=reviewer.id, su=False, context=dict(env.context, allowed_company_ids=company.ids,
    tracking_disable=True, mail_create_nosubscribe=True, mail_notify_force_send=False))
action = auth.ref('step_inventory_policy.action_policy')
menu = auth.ref('step_inventory_policy.menu_inventory_policy')
assert menu.id in auth['ir.ui.menu']._visible_menu_ids() and menu.action == action
assert action.res_model == 'stock.warehouse.orderpoint'
assert action.context == "{'default_trigger': 'manual'}"
for kind in ('list', 'kanban', 'form', 'search'):
    arch = etree.fromstring(auth['stock.warehouse.orderpoint'].get_view(
        view_id=auth.ref('step_inventory_policy.view_policy_' + kind).id, view_type=kind)['arch'])
    assert arch.xpath('//field[@name="step_inventory_criticality"]')
    if kind == 'form':
        for field in ('product_id', 'company_id', 'location_id', 'product_min_qty',
                      'product_max_qty', 'qty_multiple', 'trigger', 'route_id', 'qty_forecast', 'qty_to_order'):
            assert arch.xpath('//field[@name=$name]', name=field), field
        assert arch.xpath('//button[@name="action_replenish"]')
report = {'action_id': action.id, 'menu_id': menu.id, 'reviewer_id': reviewer.id,
          'company_id': company.id, 'views': ['list', 'kanban', 'form', 'search'], 'exercised': EXERCISE}

if EXERCISE:
    assert reviewer.has_group('purchase.group_purchase_user')
    warehouse = auth['stock.warehouse'].search([('company_id', '=', company.id)], limit=1)
    assert warehouse
    vendor = auth['res.partner'].create({'name': 'QA T337 proveedor descartable'})
    buy = auth.ref('purchase_stock.route_warehouse0_buy')
    product = auth['product.product'].create({
        'name': 'QA T337 reposición descartable', 'default_code': 'QA-T337',
        'is_storable': True, 'company_id': company.id, 'purchase_ok': True,
        'route_ids': [Command.link(buy.id)],
        'seller_ids': [Command.create({'partner_id': vendor.id, 'delay': 0, 'price': 100})],
    })
    policies = auth['stock.warehouse.orderpoint'].with_context(default_trigger='manual')
    policy = policies.create({'company_id': company.id, 'warehouse_id': warehouse.id,
        'location_id': warehouse.lot_stock_id.id, 'product_id': product.id, 'route_id': buy.id,
        'product_min_qty': 5, 'product_max_qty': 10, 'qty_multiple': 4,
        'step_inventory_criticality': 'critical'})
    assert policy.trigger == 'manual' and policy.qty_forecast == 0 and policy.qty_to_order > 0
    policy.write({'product_max_qty': 12, 'step_inventory_criticality': 'essential'})
    assert policy.qty_to_order == 12 and policy.step_inventory_criticality == 'essential'
    assert policy in policies.search([('qty_to_order', '>', 0), ('step_inventory_criticality', '=', 'essential')])
    # Native multi-company isolation, using the same existing internal profile.
    foreign = env(user=reviewer.id, su=False, context=dict(env.context, allowed_company_ids=[527]))
    assert not foreign['stock.warehouse.orderpoint'].search_count([('id', '=', policy.id)])
    try:
        with env.cr.savepoint():
            foreign['stock.warehouse.orderpoint'].browse(policy.id).read(['product_min_qty'])
        raise AssertionError('Foreign policy access was accepted')
    except AccessError:
        pass
    policy.action_replenish()
    line = auth['purchase.order.line'].search([('product_id', '=', product.id)])
    line.ensure_one()
    assert line.order_id.state == 'draft' and line.product_qty == 12
    policy.invalidate_recordset()
    assert policy.qty_to_order == 0
    line.order_id.button_confirm()
    receipt = line.order_id.picking_ids
    receipt.ensure_one()
    receipt.action_assign()
    receipt.move_ids.write({'quantity': 12, 'picked': True})
    receipt.with_context(skip_backorder=True).button_validate()
    assert receipt.state == 'done'
    policy.invalidate_recordset()
    assert policy.qty_on_hand == 12 and policy.qty_to_order == 0
    report.update(replenished=12, receipt_done=True, foreign_hidden=True)

env.cr.rollback()
print('INVENTORY_POLICY_VERIFIED ' + json.dumps(report))
