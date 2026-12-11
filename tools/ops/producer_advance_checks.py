"""Rollback-only native weekly advances, using the established monthly fixtures."""
from pathlib import Path

from lxml import etree

from fruit_proforma_checks import verify_copy_cycle


def verify_ui(business):
    ref = business.ref
    advance = ref('step_producer_advances.menu_producer_advances')
    visible = business['ir.ui.menu']._visible_menu_ids()
    assert advance.id in visible
    assert ref('step_producers.menu_step_producers_fruit_group').sequence < advance.sequence < ref('step_producers.menu_step_producers_settlement_group').sequence
    price = etree.fromstring(business['product.pricelist'].get_view(
        view_id=ref('step_producer_advances.advance_pricelist_form').id, view_type='form')['arch'])
    for name in ('step_advance_company_ids', 'currency_id', 'date_init', 'date_end', 'especie_id', 'item_ids'):
        assert price.xpath('//field[@name=%r]' % name)
    for name in ('group_type', 'country_group_ids', 'partner_ids', 'escalonado', 'cost_ids'):
        assert not price.xpath('//field[@name=%r]' % name)
    quote = etree.fromstring(business['purchase.order'].get_view(
        view_id=ref('step_producer_advances.advance_proforma_form').id, view_type='form')['arch'])
    for name in ('step_advance_pricelist_id', 'step_advance_net_due', 'step_advance_vat_due', 'step_advance_status'):
        assert quote.xpath('//field[@name=%r]' % name)
    wizard = etree.fromstring(business['step.producer.advance.prepare'].get_view(
        view_id=ref('step_producer_advances.advance_prepare_form').id, view_type='form')['arch'])
    for name in ('producer_ids', 'species_ids', 'date_from', 'date_to', 'process_cutoff', 'net_due', 'vat_due'):
        assert wizard.xpath('//field[@name=%r]' % name)
    tag = etree.fromstring(business['stock.quant.package'].get_view(
        view_id=ref('step_inventory_packing.view_quant_package_form_steps_fruit').id, view_type='form')['arch'])
    assert tag.xpath('//field[@name="step_advance_proforma_ids"]')
    assert tag.xpath('//field[@name="step_advance_market_id"]')
    if 'basis' in business['step.producer.advance.prepare']._fields:
        assert wizard.xpath('//field[@name="basis"]')
        assert wizard.xpath('//field[@name="process_cutoff"]')[0].get('required') == "basis == 'processed'"
        assert quote.xpath('//field[@name="step_advance_basis"]')
    if 'excluded_product_ids' in business['step.producer.advance.prepare']._fields:
        assert wizard.xpath('//group[@string="Exclusiones"]/field[@name="excluded_product_ids"]')
        assert quote.xpath('//field[@name="step_advance_excluded_product_ids"]')
    monthly = business['step.packing.monthly.fruit.bill']
    if 'step_monthly_excluded_product_ids' in monthly._fields:
        form = etree.fromstring(monthly.get_view(
            view_id=ref('step_packing_operations.view_monthly_fruit_bill').id, view_type='form')['arch'])
        assert form.xpath('//group[@string="Exclusiones"]/field[@name="step_monthly_excluded_product_ids"]')
    purchase = verify_purchase_ui(business)
    basis = business['step.producer.advance.prepare'].fields_get(['basis'])
    packed = 'packed_received' in dict(basis.get('basis', {}).get('selection', ()))
    if packed:
        assert wizard.xpath('//field[@name="process_cutoff"]')[0].get('invisible') == "basis != 'processed'"
        menu = ref('step_producer_advances.menu_advance_prepare')
        assert menu.id in visible
        assert menu.action.res_model == 'step.producer.advance.prepare'
    return {'menus': True, 'native_pricelist': True, 'effective_forms': True,
            'tag_proforma_links': True, 'native_purchase': purchase, 'packed_receipt_basis': packed}


def verify_reported_dates(env, plan, *, run_flow):
    """Use the reported advance's actual parameters; prepare it only in a copy."""
    from odoo import Command
    from native_business_profile import scoped_business_environment
    assert plan['ticket']==175 and plan['reviewed_message_id']==10210
    original=env['purchase.order'].browse(plan['order_id']).exists()
    assert original.step_advance_proforma and original.company_id.id==plan['company_id']
    business=scoped_business_environment(env,company=original.company_id)
    order=original.with_env(business)
    settings={'company_id':order.company_id.id,'producer_ids':[Command.set(order.partner_id.ids)],
        'species_ids':[Command.set(order.step_fruit_species_id.ids)],'pricelist_id':order.step_advance_pricelist_id.id,
        'date_from':order.step_fruit_period_start,'date_to':order.step_fruit_period_end,
        'process_cutoff':order.step_advance_cutoff,'proforma_date':order.date_order.date(),
        'net_due':order.step_advance_net_due,'vat_due':order.step_advance_vat_due}
    model=business['step.producer.advance.prepare'].with_context(tz='America/Santiago')
    wizard=model.new(settings)
    receipts=wizard._receipt_sources()
    receipt_days={str(item.id):str(wizard._receipt_day(item)) for item in receipts if str(item.id) in plan['receipt_days']}
    assert receipt_days==plan['receipt_days'],receipt_days
    orders=business['step.packing.production'].browse([int(key) for key in plan['packing_days']])
    assert {str(item.id):str(item.date) for item in orders}==plan['packing_days']
    result={'order_id':order.id,'receipt_days':receipt_days,'packing_days':plan['packing_days'],
            'copy_flow':run_flow,'live_business_writes':False}
    if run_flow:
        before={name:business[name].search_count([('company_id','=',order.company_id.id)])
                for name in ('stock.picking','stock.move','stock.quant','account.move')}
        wizard=model.create(settings)
        action=wizard.action_prepare()
        documents=business['purchase.order'].browse(action['res_id']) if action.get('res_id') else business['purchase.order'].search(action['domain'])
        rows=[row for line in documents.order_line for row in line.step_fruit_source_rows or []
              if row['receipt_id'] in plan['recovered_receipts']]
        recovered=sorted({row['receipt_id'] for row in rows})
        kilos=sum(row['quantity'] for row in rows)
        assert recovered==plan['recovered_receipts'],recovered
        assert abs(kilos-plan['recovered_kilos'])<0.0001,kilos
        assert all(row['packing_day']==plan['packing_days'][str(row['production_id'])] for row in rows)
        assert not documents.invoice_ids
        retry=wizard.action_prepare()
        again=business['purchase.order'].browse(retry['res_id']) if retry.get('res_id') else business['purchase.order'].search(retry['domain'])
        assert again==documents
        assert {name:business[name].search_count([('company_id','=',order.company_id.id)]) for name in before}==before
        result.update(recovered_receipts=recovered,recovered_kilos=round(kilos,4),idempotent=True)
    return result


def verify_advances(env, output):
    assert env.cr.dbname.startswith('MANAGEMENT_QA_')
    from odoo import Command
    from odoo.addons.step_packing_operations.models.process_control import _INTERNAL
    from odoo.addons.step_packing_fruit_proforma.purchase import _controlled
    monthly, case = verify_copy_cycle(env, output, return_fixture=True)
    admin = case['admin'](context=dict(case['admin'].context,
        allowed_company_ids=(case['branch'] | case['holding']).ids))
    business = case['business']
    branch, producer, finished = case['branch'], case['producer'], case['finished']
    case['base'].is_storable=True
    fundo = admin['step.fundo'].with_company(branch).create({'name':'QA175 smoke fundo','company_id':branch.id,
        'partner_id':producer.id,'company_ids':[Command.set((case['holding'] | branch).ids)]})
    market = admin['step.fruit.market'].create({'name':'QA175 smoke market','code':'QA175','abbreviation':'QA175'})
    packaging = admin['product.packaging'].create({'name':'QA175 smoke carton','product_id':finished.id,'qty':1})
    prices = business['product.pricelist'].create({'name':'QA175 smoke producer prices','step_advance_price':True,
        'step_advance_company_ids':[Command.set(branch.ids)],'currency_id':branch.currency_id.id})
    business['product.pricelist.item'].create({'pricelist_id':prices.id,'product_tmpl_id':finished.product_tmpl_id.id,
        'applied_on':'1_product','compute_price':'fixed','fixed_price':1.2,
        'uom_id':admin.ref('uom.product_uom_kgm').id,'step_advance_market_id':market.id,'step_advance_packaging_id':packaging.id})

    def tag(kind, code, kilos, product):
        species, variety = case['species_by_code'][code]
        record = admin['stock.quant.package'].with_company(branch).create({
            'name':'QA175 smoke %s %s'%(kind,code),'company_id':branch.id,'is_fruit_tag':True,
            'step_tag_kind':kind,'step_packing_result':'export' if kind=='E' else False,
            'step_producer_id':producer.id,'especie_id':species.id,'variedad_id':variety.id,
            'fruit_type':'conventional','step_advance_market_id':market.id,
            'step_packaging_id':packaging.id if kind=='E' else False,
            'step_tag_line_ids':[Command.create({'producer_id':producer.id,'product_id':product.id,
                'quantity':kilos if kind=='C' else kilos/10,'kilos':kilos})]})
        return record

    def receipt(record, kind):
        detail=record.step_tag_line_ids
        admin['stock.quant'].with_company(branch)._update_available_quantity(
            detail.product_id,case['warehouse'].lot_stock_id,detail.quantity,package_id=record,
            owner_id=producer if kind=='process' else None)
        record.write({'fundo_id':fundo.id})
        picking = admin['stock.picking'].with_company(branch).create({
            'company_id':branch.id,'picking_type_id':case['warehouse'].in_type_id.id,
            'partner_id':producer.id,'location_id':case['warehouse'].in_type_id.default_location_src_id.id,
            'location_dest_id':case['warehouse'].in_type_id.default_location_dest_id.id,
            'step_fruit_reception_kind':kind,'fruit_fundo_id':fundo.id,'fruit_species_id':record.especie_id.id,
            'fruit_guide_number':'QA175 smoke guide '+kind})
        admin['step.packing.picking.tag.line'].with_company(branch).create({'picking_id':picking.id,'package_id':record.id,
            'product_id':record.step_tag_line_ids.product_id.id,'tag_number':record.name,
            'quantity':record.step_tag_line_ids.quantity,'kilos':record.step_actual_kg,
            'gross_kg':record.step_actual_kg,'variety_id':record.variedad_id.id})
        picking.flush_recordset(['state','scheduled_date','date_done'])
        admin.cr.execute("UPDATE stock_picking SET state='done',scheduled_date='2026-10-29 12:00:00',date_done='2026-11-06 12:00:00' WHERE id=%s",[picking.id])
        picking.invalidate_recordset(['state','scheduled_date','date_done'],flush=False)
        record.action_step_validate_tag()

    packed = tag('E','33',1000,finished);receipt(packed,'packed')
    raw = tag('C','46',1000,case['base']);receipt(raw,'process')
    result = tag('E','46',750,finished)
    production = admin['step.packing.production'].with_company(branch).create({
        'company_id':branch.id,'date':'2026-11-03','fruit_grower_id':producer.id,
        'fruit_species_id':result.especie_id.id,'fruit_variety_id':result.variedad_id.id,
        'step_packing_input_tag_ids':[Command.set(raw.ids)],'step_packing_output_tag_ids':[Command.set(result.ids)]})
    result.write({'step_packing_production_id':production.id})
    production.with_context(_packing_control=_INTERNAL).write({'state':'closed'})
    result.action_step_validate_tag()
    counts = lambda: tuple(business[model].search_count([('company_id','=',branch.id)])
        for model in ('stock.picking','stock.move','stock.quant','stock.valuation.layer'))
    stock = counts()
    account_before = business['account.move'].search([('company_id','=',branch.id)])
    wizard = business['step.producer.advance.prepare'].with_context(tz='America/Santiago').create({
        'company_id':branch.id,'producer_ids':[Command.set(producer.ids)],'pricelist_id':prices.id,
        'date_from':'2026-10-26','date_to':'2026-10-31','process_cutoff':'2026-11-05',
        'proforma_date':'2026-11-06','net_due':'2026-11-06','vat_due':'2026-12-19'})
    packed_basis = 'packed_received' in dict(wizard.fields_get(['basis']).get('basis', {}).get('selection', ()))
    if packed_basis:
        verify_packed_advance(wizard, packed, raw.step_tag_line_ids.product_id, counts, output)
    action = wizard.action_prepare()
    quotes = business['purchase.order'].search(action['domain'])
    assert len(quotes)==2 and set(quotes.mapped('step_fruit_dte_code'))=={'33','46'}
    assert all(not quote.invoice_ids and quote.step_fruit_state=='draft' for quote in quotes)
    assert business['account.move'].search([('company_id','=',branch.id)])==account_before
    assert counts()==stock
    html, _ = business['ir.actions.report']._render_qweb_html('step_producer_advances.report_advance',quotes.ids)
    assert b'ANEXO DETALLE PROFORMA' in html and b'Fechas de pago' in html
    pdf, kind = business['ir.actions.report']._render_qweb_pdf('step_producer_advances.report_advance',quotes.ids)
    assert kind=='pdf' and pdf.startswith(b'%PDF') and len(pdf)>10000
    (Path(output)/'t175-smoke-advances.pdf').write_bytes(pdf)
    retained = quotes.filtered(lambda quote:quote.step_fruit_dte_code=='46')
    assert retained.amount_untaxed==900 and retained.amount_total==945
    line = retained.order_line
    class LayoutChecked(Exception): pass
    try:
        with admin.cr.savepoint():
            row = line.step_fruit_source_rows[0]
            large = [dict(row,tag_name='QA175-%04d'%number,quantity=row['quantity']/1000,
                received_kg=row['received_kg']/1000,amount=row['amount']/1000,
                source_amount=row['source_amount']/1000) for number in range(1,1001)]
            _controlled(line).write({'step_fruit_source_rows':large})
            pdf,kind = business['ir.actions.report']._render_qweb_pdf('step_producer_advances.report_advance',retained.ids)
            assert kind=='pdf' and pdf.startswith(b'%PDF') and len(pdf)>20000
            (Path(output)/'t175-large-advance.pdf').write_bytes(pdf)
            raise LayoutChecked()
    except LayoutChecked:
        pass
    quotes.write({'step_fruit_approval_reference':'QA175 native review'})
    quotes.action_fruit_approve()
    ordinary=quotes-retained
    ordinary.write({'step_fruit_supplier_invoice_received':True,'step_fruit_supplier_document_number':'17533'})
    quotes.action_fruit_convert()
    bills=quotes.invoice_ids
    assert len(bills)==2 and set(bills.mapped('state'))=={'draft'}
    assert set(bills.l10n_latam_document_type_id.mapped('code'))=={'33','46'}
    assert not retained.invoice_ids.l10n_latam_document_number
    for quote in quotes:
        terms=quote.invoice_ids.line_ids.filtered(lambda row:row.account_id.account_type=='liability_payable')
        by_date={str(row.date_maturity):abs(row.amount_currency) for row in terms}
        assert by_date=={'2026-11-06':quote.amount_untaxed,'2026-12-19':quote.amount_tax}
    quotes.action_fruit_convert();wizard.action_prepare()
    assert quotes.invoice_ids==bills and counts()==stock
    assert not production.purchase_bill_id
    proof = {'monthly_regression':monthly,'documents':['33','46'],'late_process':True,
        'packed_reception':True,'native_invoice_drafts':True,'two_payment_dates':True,
        'idempotent':True,'stock_preserved':True,'no_official_folio':True,'large_annex_rows':1000}
    if packed_basis:
        proof['packed_receipt_advance'] = {'net_kilos': 1000, 'draft_invoice': True, 'no_duplicate': True}
    if 'basis' in wizard._fields:
        received = tag('C', '33', 625, case['base'])
        receipt(received, 'process')
        business['product.pricelist.item'].create({
            'pricelist_id': prices.id, 'product_tmpl_id': case['base'].product_tmpl_id.id,
            'applied_on': '1_product', 'compute_price': 'fixed', 'fixed_price': 0.8,
            'uom_id': admin.ref('uom.product_uom_kgm').id,
        })
        values = {'basis': 'received', 'process_cutoff': False}
        if 'excluded_product_ids' in wizard._fields:
            iqf = admin['product.product'].with_company(branch).create({
                'name': 'QA198 Comercial IQF sin tarifa', 'is_storable': True,
                'uom_id': case['base'].uom_id.id, 'uom_po_id': case['base'].uom_id.id,
            })
            excluded = tag('C', '33', 150, iqf)
            receipt(excluded, 'process')
            values['excluded_product_ids'] = [Command.set(iqf.ids)]
        before = counts()
        receipt_wizard = wizard.copy(values)
        prepared = business['purchase.order'].browse(receipt_wizard.action_prepare()['res_id'])
        assert prepared.step_advance_basis == 'received' and not prepared.step_advance_cutoff
        assert prepared.step_fruit_tag_ids == received and prepared.order_line.product_qty == 625
        assert prepared.amount_untaxed == 500 and not prepared.step_fruit_production_ids
        assert receipt_wizard.action_prepare()['res_id'] == prepared.id and counts() == before
        html, _ = business['ir.actions.report']._render_qweb_html('step_producer_advances.report_advance', prepared.ids)
        assert b'Anticipo por kilos recibidos' in html and b'Corte proceso' not in html and b'Kg export.' not in html
        if 'excluded_product_ids' in wizard._fields:
            assert prepared.step_advance_excluded_product_ids == iqf
            assert not excluded.step_advance_proforma_ids
            assert b'QA198 Comercial IQF sin tarifa' not in html
            proof['excludes_unpriced_product'] = True
        pdf, kind = business['ir.actions.report']._render_qweb_pdf('step_producer_advances.report_advance', prepared.ids)
        assert kind == 'pdf' and pdf.startswith(b'%PDF') and len(pdf) > 10000
        (Path(output) / 't195-received-advance.pdf').write_bytes(pdf)
        proof['received_net_kilos'] = prepared.order_line.product_qty
    return proof


def verify_packed_advance(wizard, tag, raw_product, stock_counts, output):
    from odoo.exceptions import UserError

    class Checked(Exception):
        pass

    before = stock_counts()
    try:
        with wizard.env.cr.savepoint():
            packed = wizard.copy({'basis': 'packed_received', 'process_cutoff': False})
            assert packed._receipt_sources() == tag.step_reception_tag_line_ids.picking_id
            action = packed.action_prepare()
            quote = wizard.env['purchase.order'].browse(action['res_id'])
            assert quote.step_advance_basis == 'packed_received' and not quote.step_advance_cutoff
            assert quote.step_fruit_tag_ids == tag and not quote.step_fruit_production_ids
            assert quote.order_line.product_qty == 1000 and quote.amount_untaxed == 1200
            assert packed.action_prepare()['res_id'] == quote.id
            received = wizard.copy({'basis': 'received', 'process_cutoff': False})
            received.excluded_product_ids = raw_product
            try:
                received.action_prepare()
            except UserError as exc:
                assert 'No hay kilos disponibles' in str(exc)
            else:
                raise AssertionError('A packed tag was reused by the received-kilos advance')
            reports = wizard.env['ir.actions.report']
            report = 'step_producer_advances.report_advance'
            html, _ = reports._render_qweb_html(report, quote.ids)
            assert b'Anticipo por fruta embalada recibida' in html
            assert b'Corte proceso' not in html and b'Kg export.' not in html
            pdf, kind = reports._render_qweb_pdf(report, quote.ids)
            assert kind == 'pdf' and pdf.startswith(b'%PDF') and len(pdf) > 10000
            (Path(output) / 't258-packed-advance.pdf').write_bytes(pdf)
            quote.step_fruit_approval_reference = 'QA258 revisión de anticipo'
            quote.action_fruit_approve()
            quote.write({'step_fruit_supplier_invoice_received': True, 'step_fruit_supplier_document_number': '25833'})
            quote.action_fruit_convert()
            bill = quote.invoice_ids
            assert bill.state == 'draft' and bill.l10n_latam_document_type_id.code == '33'
            assert bill.invoice_line_ids.quantity == 1000 and stock_counts() == before
            raise Checked()
    except Checked:
        pass


def verify_purchase_ui(business):
    """T190: native actions must resolve their default form without proforma context."""
    from odoo.tools.safe_eval import safe_eval
    ref = business.ref
    native = ref('purchase.purchase_order_form')
    model = business['purchase.order']
    assert business['ir.ui.view'].default_view('purchase.order', 'form') == native.id
    visible = business['ir.ui.menu']._visible_menu_ids()
    for menu_id, action_id in (
            ('purchase.menu_purchase_rfq', 'purchase.purchase_rfq'),
            ('purchase.menu_purchase_form_action', 'purchase.purchase_form_action')):
        menu = ref(menu_id)
        assert menu.id in visible and menu.action == ref(action_id)
        action = menu.action._get_action_dict()
        form = next(view for view, kind in action['views'] if kind == 'form')
        data = model.get_view(view_id=form, view_type='form')
        assert data['id'] == native.id
        arch = etree.fromstring(data['arch'])
        assert arch.get('create') != '0'
        assert arch.xpath("//button[@name='button_confirm']")
        assert arch.xpath("//button[@name='action_create_invoice']")
        assert not arch.xpath("//button[@name='action_fruit_approve']")
        assert not safe_eval(action['context']).get('default_step_fruit_proforma')
        assert ('step_fruit_proforma', '=', False) in safe_eval(action['domain'])
    for menu_id, action_id in (
            ('menu_purchase_prepare_fruit', 'step_packing_operations.action_monthly_fruit_bill'),
            ('menu_purchase_fruit_list', 'step_packing_fruit_proforma.fruit_proforma_action')):
        menu = ref('step_packing_fruit_proforma.' + menu_id)
        assert menu.id in visible and menu.action == ref(action_id)
        assert menu.parent_id.parent_id == ref('purchase.menu_purchase_root')
    action = ref('step_packing_fruit_proforma.fruit_proforma_action')._get_action_dict()
    assert next(view for view, kind in action['views'] if kind == 'form') == ref('step_packing_fruit_proforma.fruit_proforma_form').id
    action = ref('step_producer_advances.action_advance_proformas')._get_action_dict()
    assert next(view for view, kind in action['views'] if kind == 'form') == ref('step_producer_advances.advance_proforma_form').id
    return {'menus': True, 'default_form': True, 'confirmation_and_billing': True,
            'separate_proforma_actions': True, 'existing_records_preserved': True}
