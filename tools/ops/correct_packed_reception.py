"""Apply the authorized T318 correction to intact Packing receptions in Cerro."""

from decimal import Decimal
from hashlib import sha256
import json


def require(condition, message):
    if not condition:
        raise ValueError(message)


def validate_plan(plan):
    rows = plan['tags']
    require(plan['ticket'] == 318 and plan['database'] == 'CERRO_EL_PLOMO', 'Wrong case or database')
    require(len(rows) == len({row['name'] for row in rows}) == 41, 'Invalid tag scope')
    require(len({row['receipt'] for row in rows}) == 16 and sum(row['boxes'] for row in rows) == 6416,
            'Invalid receipt or box scope')
    require(sum(Decimal(row['kilos']) for row in rows) == Decimal('22440.44'), 'Invalid weight')
    require(len(set(plan['order_ids'])) == 7 and plan['approved_id'] in plan['order_ids'], 'Invalid purchase scope')


def repair(env, plan):
    from lxml import etree
    from odoo import Command
    from odoo.addons.step_inventory_packing.models.fruit_package import (
        StepFruitPackageLine, StockQuantPackage,
    )
    from odoo.addons.step_packing_fruit_proforma.purchase import _controlled
    from odoo.addons.step_packing_reception_revision.models.product_correction import _CORRECTION
    from odoo.addons.step_producer_advances.claims import lock_companies
    from odoo.tools.float_utils import float_compare
    from native_business_profile import scoped_existing_user_environment

    validate_plan(plan)
    require(env.cr.dbname == plan['database'] or env.cr.dbname.startswith('MANAGEMENT_QA_CERRO_t318_'),
            'Unexpected database')
    company = env['res.company'].browse(plan['company_id']).exists()
    business = scoped_existing_user_environment(env, plan['user_id'], company)
    business = business(context=dict(business.context, tracking_disable=True, mail_notrack=True,
                                    mail_create_nosubscribe=True, mail_notify_force_send=False,
                                    tz='America/Santiago'))
    require(business.user.has_group('stock.group_stock_manager'), 'Inventory manager required')
    env.cr.execute("SET LOCAL lock_timeout='12s'")
    lock_companies(company)
    env.cr.execute('LOCK TABLE stock_picking, stock_move, stock_move_line, stock_quant, stock_quant_package, '
                   'step_packing_picking_tag_line, step_fruit_package_line, purchase_order, purchase_order_line '
                   'IN SHARE ROW EXCLUSIVE MODE')
    env.invalidate_all()

    source, target = [business['product.product'].search([('default_code', '=', plan[k])])
                      for k in ('source', 'target')]
    old = business['product.packaging'].browse(plan['source_packaging_id']).exists()
    packaging = business['product.packaging'].browse(plan['target_packaging_id']).exists()
    category = business['step.management.fruit.category'].browse(plan['category_id']).exists()
    fruit_class = business['step.management.fruit.class'].browse(plan['fruit_class_id']).exists()
    kg = business.ref('uom.product_uom_kgm')
    require(len(source) == len(target) == 1 and old.product_id == source and packaging.product_id == target
            and source.uom_id == kg and source.tracking == target.tracking == 'lot'
            and target.is_storable and packaging.step_packaging_group == 'export'
            and Decimal(str(packaging.qty)) == Decimal('3.5') and fruit_class.category_id == category
            and category.name == 'Exportación', 'Product, units or native masters differ')

    receipts = business['stock.picking'].search([
        ('company_id', '=', company.id), ('name', 'in', sorted({row['receipt'] for row in plan['tags']}))])
    tags = business['stock.quant.package'].search([
        ('company_id', '=', company.id), ('name', 'in', [row['name'] for row in plan['tags']])])
    rows = receipts.fruit_tag_line_ids
    require(len(receipts) == 16 and len(tags) == len(rows) == 41 and rows.package_id == tags,
            'Receipt compositions changed')
    require(len(set(tags.mapped('name'))) == 41 and all(r.picking_type_code == 'incoming' and r.state == 'done'
            and not (r.return_ids or r.step_fruit_reversal_id or r.backorder_ids) for r in receipts),
            'Receipt history differs')
    modes = set(zip(receipts.mapped('step_fruit_reception_kind'), receipts.mapped('state')))
    require(len(modes) == 1 and next(iter(modes))[0] in ('process', 'packed'), 'Partial correction')
    already = receipts[0].step_fruit_reception_kind == 'packed'
    for records in (receipts, rows, tags, tags.step_tag_line_ids):
        records.check_access('write')
    require(not business['step.packing.production'].sudo().search_count([
                '|', ('step_packing_input_tag_ids', 'in', tags.ids), ('step_packing_output_tag_ids', 'in', tags.ids)])
            and not business['step.packing.repack.line'].sudo().search_count([
                '|', ('source_package_id', 'in', tags.ids), ('target_package_id', 'in', tags.ids)])
            and not business['step.fruit.package.line'].sudo().search_count([('source_package_id', 'in', tags.ids)])
            and not (tags.step_packing_production_id or tags.step_export_shipment_ids or tags.step_guide_ids
                     or tags.step_invoice_ids or tags.step_dus_shipment_ids or tags.step_bl_shipment_ids),
            'A tag is already in an operational downstream document')

    purchases = business['purchase.order'].search([
        ('company_id', '=', company.id), ('step_fruit_proforma', '=', True),
        ('step_fruit_state', '!=', 'cancel'), ('step_fruit_tag_ids', 'in', tags.ids)])
    require(set(purchases.ids) == set(plan['order_ids']), 'Active purchases changed')
    for order in purchases:
        order.check_access('write')
        approved = order.id == plan['approved_id']
        require((order.state, order.step_fruit_state) == (('purchase', 'approved') if approved else ('draft', 'draft'))
                and not (order.invoice_ids or order.step_fruit_legacy_move_ids or order.picking_ids
                         or order.order_line.move_ids or order.order_line.invoice_lines),
                f'Purchase was billed, moved or changed: {order.name}')

    def finance():
        return {order.name: {
            'state': order.state, 'business_state': order.step_fruit_state,
            'totals': [order.amount_untaxed, order.amount_tax, order.amount_total],
            'approved': [order.step_fruit_approved_untaxed, order.step_fruit_approved_tax,
                         order.step_fruit_approved_total],
            'rate': order.step_advance_exchange_rate, 'monthly_rate': order.step_monthly_exchange_rate,
            'tax_groups': sorted([group['id'], group['tax_amount_currency']]
                for subtotal in (order.tax_totals or {}).get('subtotals', [])
                for group in subtotal.get('tax_groups', [])),
            'due_dates': [str(order.step_advance_net_due), str(order.step_advance_vat_due)],
            'retention': order.step_fruit_withholding_tax_id.id,
            'tags': sorted(order.step_fruit_tag_ids.ids), 'receipts': sorted(order.step_fruit_receipt_ids.ids),
        } for order in purchases}

    def protected_counts():
        tables = ('account_move', 'account_move_line', 'stock_valuation_layer', 'mail_mail', 'mail_notification')
        totals = {}
        for table in tables:
            env.cr.execute('SELECT count(*),max(id) FROM ' + table)
            totals[table] = env.cr.fetchone()
        return totals

    def dashboard():
        days = business['step.packing.order']
        dates = [days._dashboard_day(receipt.date_done) for receipt in receipts]
        return days.get_dashboard_data('custom', min(dates), max(dates))

    def has_tags(panel, key):
        return set(panel['actions'][key]['domain'][0][2]).intersection(tags.ids)

    before_finance = finance()
    before_accounts = protected_counts()
    panel = dashboard()
    old_moves = receipts.move_ids.read(['product_id', 'quantity', 'product_uom', 'product_packaging_id'])
    old_lines = receipts.move_line_ids.read(['product_id', 'quantity', 'product_uom_id', 'owner_id', 'lot_id',
                                             'result_package_id', 'location_id', 'location_dest_id'])
    move_model = business['stock.move'].with_context(_receipt_product_correction=_CORRECTION, inventory_mode=False)
    reason = 'T318 - Recepción de fruta embalada'
    audit_domain = [('step_receipt_correction_line_id', 'in', rows.ids)]
    corrections = move_model.search([*audit_domain, ('step_receipt_correction_reason', '=', reason)])
    previous = move_model.search([*audit_domain, ('step_receipt_correction_reason', '!=', reason)])
    require(len(corrections) == (82 if already else 0), 'Unexpected partial T318 correction')
    audit_fields = ['product_id', 'state', 'quantity', 'step_receipt_correction_line_id',
                    'step_receipt_correction_direction', 'step_receipt_correction_reason']
    prior_state = previous.read(audit_fields)
    histories = business['stock.move.line'].sudo().search([
        ('state', '!=', 'cancel'), '|', ('package_id', 'in', tags.ids), ('result_package_id', 'in', tags.ids)])
    inputs = {}
    trace = {}
    for spec in plan['tags']:
        tag = tags.filtered(lambda item: item.name == spec['name'])
        row = rows.filtered(lambda item: item.package_id == tag)
        receipt = row.picking_id
        detail = tag.step_tag_line_ids
        quant = tag.quant_ids.filtered(lambda item: item.quantity or item.reserved_quantity)
        original = histories.filtered(lambda line: line.picking_id == receipt and line.result_package_id == tag)
        trail = histories.filtered(lambda line: line.package_id == tag or line.result_package_id == tag)
        prior = previous.filtered(lambda move: move.step_receipt_correction_line_id == row)
        require(len(detail) == len(quant) == len(original) == 1
                and all(line.move_id in (corrections | prior) for line in trail - original)
                and original.state == 'done' and original.lot_id, f'Unexpected stock history: {tag.name}')
        if prior:
            require(len(prior) == 2 and all(move.state == 'done' for move in prior)
                    and {move.step_receipt_correction_direction: move.product_id for move in prior} ==
                        {'remove': original.product_id, 'add': source}
                    and not (prior.stock_valuation_layer_ids or prior.picking_id),
                    f'Unexpected earlier product correction: {tag.name}')
        else:
            require(original.product_id == source, f'Original stock product differs: {tag.name}')
        require(receipt.name == spec['receipt'] and tag.step_process_reception_id == receipt
                and tag.harvest_date.isoformat() == spec['harvest'] and tag.variedad_id.name == spec['variety']
                and tag.step_tag_state == 'validated' and quant.location_id.complete_name == spec['location']
                and quant.location_id == receipt.location_dest_id and quant.location_id.usage == 'internal'
                and quant.company_id == company and quant.owner_id == original.owner_id == detail.producer_id
                and quant.owner_id != company.partner_id and not quant.reserved_quantity
                and tag.step_producer_id == detail.producer_id
                and tag.box_count == row.box_count == detail.boxes == spec['boxes']
                and float_compare(tag.step_actual_kg, float(spec['kilos']), precision_digits=2) == 0
                and float_compare(row.kilos, detail.kilos, precision_digits=2) == 0
                and row.stock_lot_id == detail.lot_id == quant.lot_id
                and quant.lot_id.name == original.lot_id.name and quant.lot_id.company_id == company,
                f'Manifest, custody or weight differs: {tag.name}')
        product = target if already else source
        quantity = float(Decimal(spec['boxes']) * Decimal(str(packaging.qty)))
        expected_quantity = quantity if already else float(spec['kilos'])
        require(tag.step_tag_kind == ('E' if already else 'C')
                and quant.product_id == detail.product_id == row.product_id == product
                and row.packaging_id == tag.step_packaging_id == (packaging if already else old)
                and float_compare(quant.quantity, expected_quantity, precision_rounding=product.uom_id.rounding) == 0
                and float_compare(detail.quantity, quant.quantity, precision_rounding=product.uom_id.rounding) == 0,
                f'Current product, packaging or stock differs: {tag.name}')
        inputs[row.id] = (row, tag, detail, quant, quantity)
        trace[tag.name] = [row.id, tag.id, detail.id, original.id, original.lot_id.name, quant.owner_id.id,
                           quant.location_id.id, sorted(prior.ids)]

    def reclassify(row, tag, detail, quant, quantity):
        wizard = business['step.reception.product.correction'].new({
            'picking_id': row.picking_id.id, 'product_id': target.id, 'reason': 'T318',
        })
        lot = wizard._replacement_lot(quant.lot_id)
        owner, location = quant.owner_id, quant.location_id
        loss = source.with_company(company).property_stock_inventory
        gain = target.with_company(company).property_stock_inventory
        require(loss and gain and all(not place.scrap_location and place.company_id == company
                                     and place.usage == 'inventory' for place in loss | gain),
                'Company adjustment locations required')
        entries = []
        for direction, item, item_lot, amount, src, dst, package_id, result_id in (
            ('remove', source, quant.lot_id, quant.quantity, location, loss, tag.id, False),
            ('add', target, lot, quantity, gain, location, False, tag.id),
        ):
            entries.append(dict(
                name=f'T318 - {tag.name}', origin=row.picking_id.name, company_id=company.id,
                product_id=item.id, product_uom=item.uom_id.id, product_uom_qty=amount,
                picking_id=False, location_id=src.id, location_dest_id=dst.id, state='confirmed',
                is_inventory=True, picked=True, restrict_partner_id=owner.id,
                step_receipt_correction_line_id=row.id, step_receipt_correction_direction=direction,
                step_receipt_correction_reason=reason,
                move_line_ids=[Command.create(dict(
                    company_id=company.id, product_id=item.id, product_uom_id=item.uom_id.id,
                    quantity=amount, lot_id=item_lot.id, location_id=src.id, location_dest_id=dst.id,
                    owner_id=owner.id, package_id=package_id, result_package_id=result_id, picked=True))],
            ))
        movements = move_model.create(entries)
        movements._action_done(cancel_backorder=True)
        require(all(move.state == 'done' for move in movements) and
                not (movements.stock_valuation_layer_ids or movements.picking_id), 'Unexpected valuation or picking')
        # Temporarily bypass the validated-tag immutability guards just as the
        # native product correction does. Scope, stock and downstream use were checked above.
        detail._check_open_ot()
        super(StepFruitPackageLine, detail).write({'product_id': target.id, 'lot_id': lot.id, 'quantity': quantity})
        row.with_context(_receipt_product_correction=_CORRECTION).write({
            'product_id': target.id, 'packaging_id': packaging.id, 'quantity': quantity,
            'uom_id': target.uom_id.id, 'stock_lot_id': lot.id, 'category_id': category.id,
        })
        super(StockQuantPackage, tag).write({
            'step_tag_kind': 'E', 'step_packing_result': 'export', 'step_packaging_id': packaging.id,
            'fruit_category_id': category.id, 'fruit_class_id': fruit_class.id,
        })
        tag._check_step_tag()

    def purchase_detail():
        result = {}
        for order in purchases:
            seen = {}
            for line in order.order_line:
                sources = line.step_fruit_source_rows or []
                for item in sources:
                    tag_id = item['tag_id']
                    require(tag_id not in seen, f'Duplicate purchase source: {order.name}')
                    seen[tag_id] = item
            require(set(seen) == set(order.step_fruit_tag_ids.ids), f'Incomplete source annex: {order.name}')
            result[order.name] = seen
        return result

    before_details = purchase_detail()
    linked = set().union(*(set(items) for items in before_details.values())).intersection(tags.ids)
    require(linked == set(tags.ids), 'Purchase coverage changed')
    old_sources = [item for items in before_details.values() for tag_id, item in items.items() if tag_id in linked]
    require(all(item['priced_product_id'] == (target.id if already else source.id)
                and item['packaging_id'] == (packaging.id if already else old.id) for item in old_sources),
            'A purchase source has a different product or packaging')

    def correct_purchases():
        for line in purchases.order_line:
            before = line.step_fruit_source_rows or []
            affected = [item for item in before if item['tag_id'] in linked]
            if not affected:
                continue
            updated = {item['tag_id']: dict(item, priced_product_id=target.id, priced_product_name=target.display_name,
                                            packaging_id=packaging.id, packaging_name=packaging.name)
                       for item in affected}
            if not line.order_id.step_advance_proforma:
                _controlled(line).write({'step_fruit_source_rows': [updated.get(item['tag_id'], item) for item in before]})
                continue
            remaining = [item for item in before if item['tag_id'] not in updated]
            change = dict(step_fruit_source_rows=list(updated.values()), step_advance_priced_product_id=target.id,
                          step_advance_packaging_id=packaging.id, name=f'Anticipo kg - {target.display_name}')
            if not remaining:
                _controlled(line).write(change)
                continue
            mixed = _controlled(line)
            # Split a mixed subtotal by its original priced quantities. Both
            # lines keep the billing product, supplier price, tax set and currency.
            copy = mixed.copy_data()[0]
            copy.update(change, order_id=line.order_id.id, price_unit=line.price_unit,
                        product_qty=sum(item['quantity'] for item in affected),
                        step_fruit_tag_line_ids=[Command.set([item['tag_line_id'] for item in affected])],
                        step_fruit_expense_account_id=line.step_fruit_expense_account_id.id)
            mixed.write({'step_fruit_source_rows': remaining, 'product_qty': sum(item['quantity'] for item in remaining),
                         'step_fruit_tag_line_ids': [Command.set([item['tag_line_id'] for item in remaining])]})
            _controlled(business['purchase.order.line']).create(copy)

    if not already:
        require(has_tags(panel, 'stock_input_kg') == set(tags.ids) and not has_tags(panel, 'stock_export_kg'),
                'Input stock panel differed before correction')
        for row_id in sorted(inputs):
            reclassify(*inputs[row_id])
        receipts.write({'step_fruit_reception_kind': 'packed', 'fruit_category_id': category.id,
                        'step_fruit_origin_class_id': fruit_class.id})
        correct_purchases()

    env.flush_all()
    env.invalidate_all()
    require(protected_counts() == before_accounts and finance() == before_finance, 'Accounting or purchase totals changed')
    require(receipts.move_ids.read(['product_id', 'quantity', 'product_uom', 'product_packaging_id']) == old_moves and
            receipts.move_line_ids.read(['product_id', 'quantity', 'product_uom_id', 'owner_id', 'lot_id',
                                         'result_package_id', 'location_id', 'location_dest_id']) == old_lines,
            'Original ledger changed')
    receipts._check_step_fruit_reception()
    for row, tag, detail, _, quantity in inputs.values():
        quant = tag.quant_ids.filtered(lambda item: item.quantity or item.reserved_quantity)
        require(len(quant) == 1 and quant.owner_id == detail.producer_id
                and quant.product_id == detail.product_id == row.product_id == target
                and quant.lot_id == detail.lot_id == row.stock_lot_id and not quant.reserved_quantity
                and float_compare(quant.quantity, quantity, precision_rounding=target.uom_id.rounding) == 0
                and tag.fruit_category_id == row.category_id == category and tag.fruit_class_id == fruit_class
                and tag.step_tag_kind == 'E' and tag.step_packing_result == 'export'
                and row.packaging_id == tag.step_packaging_id == packaging
                and row.picking_id.step_fruit_reception_kind == 'packed', 'Corrected tag failed verification')

    detail_after = purchase_detail()
    for name, original in before_details.items():
        expected = {k: (dict(item, priced_product_id=target.id, priced_product_name=target.display_name,
                             packaging_id=packaging.id, packaging_name=packaging.name)
                        if k in linked else item) for k, item in original.items()}
        require(detail_after[name] == expected, 'Unexpected source or price change')
    for order in purchases:
        if order.step_advance_proforma:
            service = business['report.step_producer_advances.report_advance']
            report_rows = service._advance_data(order)['rows']
        else:
            service = business['report.step_packing_fruit_proforma.report_fruit_proforma']
            report_rows = service._get_report_values(order.ids)['annex_by_document'][order.id]
        require({item['tag_id'] for item in report_rows} == set(detail_after[order.name])
                and all(item['priced_product_id'] == target.id and item['packaging_id'] == packaging.id
                        for item in report_rows if item['tag_id'] in linked), 'Purchase report differs')

    require(previous.read(audit_fields) == prior_state, 'Earlier product corrections changed')
    corrections = move_model.search([*audit_domain, ('step_receipt_correction_reason', '=', reason)])
    require(len(corrections) == 82 and all(move.state == 'done' for move in corrections)
            and not corrections.stock_valuation_layer_ids, 'Correction ledger differs')
    menu = business.ref('step_packing_operations.menu_packing_reception_packed')
    require(menu.id in business['ir.ui.menu']._visible_menu_ids(), 'Packed reception menu inaccessible')
    form_id = dict((kind, view) for view, kind in menu.action.views)['form']
    form = etree.fromstring(receipts.get_view(view_id=form_id or None, view_type='form')['arch'])
    require(form.xpath("//field[@name='fruit_tag_line_ids']"), 'Packed receipt form missing distribution')
    data = receipts.web_read({'name': {}, 'step_fruit_reception_kind': {}, 'fruit_tag_line_ids': {
        'fields': {'product_id': {}, 'packaging_id': {}, 'kilos': {}, 'box_count': {}}}})
    require(len(data) == 16 and all(row['step_fruit_reception_kind'] == 'packed' for row in data),
            'Packed reception form differs')
    report = business['step.fruit.reception.report'].search([('tag_line_id', 'in', rows.ids)])
    require(len(report) == 41 and report.product_id == target and report.packaging_id == packaging
            and set(report.mapped('reception_kind')) == {'packed'} and round(sum(report.mapped('kilos')), 2) == 22440.44
            and sum(report.mapped('boxes')) == 6416, 'Reception report differs')
    panel = dashboard()
    require(not has_tags(panel, 'stock_input_kg') and
            all(has_tags(panel, key) == set(tags.ids) for key in ('stock_export_kg', 'received_export_kg')),
            'Packing panel differs')
    snapshot = sha256(json.dumps([trace, old_moves, old_lines, prior_state, detail_after],
                                 sort_keys=True).encode()).hexdigest()
    return {'database': env.cr.dbname, 'scope_fingerprint': snapshot, 'receipts': sorted(receipts.mapped('name')), 'tags': sorted(tags.mapped('name')),
            'documents': before_finance, 'source_rows': len(old_sources), 'boxes': 6416, 'kilos': 22440.44,
            'correction_moves': len(corrections), 'stock_uom_qty': sum(v[-1] for v in inputs.values()),
            'native_forms_and_reports': True, 'missing_receipts': [], 'already_applied': already,
            'updated_rows': 0 if already else len(tags)}


if __name__ == '__main__':
    from guarded_cerro_data_repair import main
    main('correct_packed_reception', 318)
