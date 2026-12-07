"""T83 effective form, fixed sections, native PDFs and role workflow; rollback."""
import importlib, json
from pathlib import Path
from types import SimpleNamespace
from lxml import etree
from odoo.tests.common import new_test_user
from odoo.tools.safe_eval import safe_eval
from odoo.addons.step_export_shipping_design.tests.test_shipping import ShippingCase

try:
    for name, version in EXPECTED.items():
        module=env['ir.module.module'].search([('name','=',name)])
        assert module.state=='installed' and module.latest_version==version
        assert Path(importlib.import_module('odoo.addons.'+name).__file__).resolve().parent==Path(ROOT)/name
    if SHIPPING_ANALYTIC_BASELINE is not None:
        baseline = SHIPPING_ANALYTIC_BASELINE
        orders = env['sale.order'].browse(baseline['orders']).exists()
        assert set(orders.ids) == set(baseline['orders'])
        recovered = orders.export_analytic_account_id
        assert len(recovered) == len(orders)
        for note in orders:
            analytic = note.export_analytic_account_id
            assert analytic.company_id == note.company_id and analytic.active
            assert analytic.plan_id.with_context(lang='en_US').name == 'Embarque' or analytic.plan_id.with_context(lang='es_CL').name == 'Embarque'
            accepted = {str(note.export_folio), 'M%04d' % note.export_folio}
            assert accepted & {analytic.with_context(lang=lang).name for lang in ('en_US', 'es_CL')}
        shipments = env['step.export.export'].browse(baseline['shipments']).exists()
        assert set(shipments.ids) == set(baseline['shipments'])
        assert all(record.provision_analytic_account_id == record.folio_sale_order_id.export_analytic_account_id
                   for record in shipments)
        added = env['account.analytic.account'].with_context(active_test=False).search([
            ('id', '>', baseline['account_max']),
        ])
        assert added == recovered.filtered(lambda account: account.id > baseline['account_max'])
        sale_form = etree.fromstring(env['sale.order'].get_view(
            view_id=env.ref('sale.view_order_form').id, view_type='form')['arch'])
        assert sale_form.xpath('.//field[@name="export_analytic_account_id"]')
        assert env.ref('step_export.menu_step_export_sale_orders').id in env['ir.ui.menu']._visible_menu_ids()
        assert env['account.analytic.account'].get_view(view_type='form')['model'] == 'account.analytic.account'
        print('MANAGEMENT_REGISTRY_OK ' + json.dumps({
            'ticket': 294, 'sales_notes': len(orders), 'new_accounts': len(added),
            'shipments_linked': len(shipments), 'sales_menu': True, 'analytic_form': True,
        }))
    if tuple(map(int, EXPECTED['step_export_shipping_design'].split('.'))) >= (18, 0, 1, 0, 4):
        company_settings = etree.fromstring(env['res.company'].get_view(
            view_id=env.ref('step_export_shipping_design.folio_company_form').id, view_type='form')['arch'])
        sales_form = etree.fromstring(env['sale.order'].get_view(
            view_id=env.ref('sale.view_order_form').id, view_type='form')['arch'])
        invoice_form = etree.fromstring(env['account.move'].get_view(
            view_id=env.ref('account.view_move_form').id, view_type='form')['arch'])
        assert company_settings.xpath('.//field[@name="export_auto_analytic"]')
        assert sales_form.xpath('.//field[@name="export_analytic_season_id"]')
        assert invoice_form.xpath('.//field[@name="export_folio_sale_order_id"]')
        assert env.ref('step_export_shipping_design.folio_company_menu').id in env['ir.ui.menu']._visible_menu_ids()
        print('MANAGEMENT_REGISTRY_OK ' + json.dumps({'ticket': 295, 'settings_menu': True,
            'sales_form': True, 'invoice_form': True}))
    fixture=env(context=dict(env.context,chart_template_load=True))
    shipment,order=ShippingCase.sample(SimpleNamespace(env=fixture))
    user=new_test_user(shipment.env,login='qa-t81-live-operator',groups='sales_team.group_sale_salesman',company_id=shipment.company_id.id,company_ids=[(6,0,shipment.company_id.ids)])
    order.user_id=user
    record=shipment.with_user(user).with_context(chart_template_load=False)
    assert record.env.ref('step_export.menu_step_export_shipping_instruction').id in record.env['ir.ui.menu']._visible_menu_ids()
    arch=etree.fromstring(record.get_view(view_id=record.env.ref('step_export.view_step_export_export_form').id,view_type='form')['arch'].encode())
    assert all(arch.xpath('.//field[@name="%s"]'%n) for n in ('booking','freight_payment','documentation_ids','freight_ids','quality_id','folio_sale_order_id'))
    if tuple(map(int, EXPECTED['step_export_shipping_design'].split('.'))) >= (18, 0, 1, 0, 2):
        receiver, = arch.xpath('.//field[@name="receiver_id"]')
        assert arch.xpath('.//field[@name="folio_commercial_partner_id" and @invisible="1"]')
        receiver_domain = safe_eval(receiver.get('domain'), {'folio_commercial_partner_id': order.partner_id.commercial_partner_id.id})
        assert ('commercial_partner_id', '=', order.partner_id.commercial_partner_id.id) in receiver_domain
        print('MANAGEMENT_REGISTRY_OK ' + json.dumps({'ticket': 276, 'shipment_form': True, 'folio_receiver_domain': True}))
    assert arch.xpath('.//button[@name="action_complete_instruction_freights"]')
    assert dict(record._fields['freight_payment']._description_selection(record.env))=={'collect':'Collect','prepaid':'Prepaid'}
    assert record.shipment_number==order.export_document_number=='257'
    if SHIPPING_ANALYTIC_BASELINE is not None:
        assert order.state == 'draft' and order.export_analytic_account_id == shipment.provision_analytic_account_id
    assert order.with_user(user)._prepare_invoice()['export_folio_sale_order_id']==order.id
    record.documentation_ids[0].write({'originals':5,'status':'sent','date':'2026-11-13'})
    record.action_validate_shipment(); assert record.state=='validated'
    reports=record.env['ir.actions.report']
    html,_=reports._render_qweb_html('step_export_shipping_design.instruction',record.ids)
    assert all(s in html.decode() for s in ('QA BOOKING 81','QA Brand','QA Shipping Quality','FLETES Y DOCUMENTACIÓN','257'))
    tree=etree.HTML(html)
    assert len(tree.xpath('//div[@data-section="documentation"]//tbody/tr'))==5
    assert not tree.xpath('//div[@data-section="documentation"]//th[text()="Estado"]')
    assert len(tree.xpath('//div[@data-section="freights"]//tbody/tr'))==14
    assert tree.xpath('//div[@data-section="product"]//th[text()="CANTIDAD DE CAJAS/SACOS"]')
    assert tree.xpath('//th[@class="critical" and text()="CANTIDAD CONTENEDORES"]')
    original=record.freight_ids.ids
    record.action_complete_instruction_freights()
    assert record.freight_ids.ids==original
    core=record.freight_ids.filtered(lambda f:f.concept_id.name=='THC')
    core.payment='prepaid'
    assert any(row['payment']=='Prepaid' for row in record._instruction_freights())
    # Actual Odoo PDF converter, including paper format and page boundaries.
    pdf,_=reports._render_qweb_pdf('step_export_shipping_design.instruction',record.ids)
    assert pdf.startswith(b'%PDF') and len(pdf)>5000
    Path(OUTPUT,'instruction-preview.pdf').write_bytes(pdf)
    Path(OUTPUT,'instruction-preview.html').write_bytes(html)
    record.notes=''.join('<p>Observación de prueba %02d: coordinación de carga, documentos y entrega.</p>'%i for i in range(18))
    record.line_ids.copy({'shipment_id':record.id,'label':'QA Second Brand'})
    long_pdf,_=reports._render_qweb_pdf('step_export_shipping_design.instruction',record.ids)
    assert long_pdf.startswith(b'%PDF')
    Path(OUTPUT,'instruction-long-preview.pdf').write_bytes(long_pdf)
    print('MANAGEMENT_REGISTRY_OK '+json.dumps({'ticket':83,'versions':EXPECTED,'menus':True,'forms':True,
        'shared_folio':True,'invoice_source':True,'documentation':True,'freights':True,'native_pdf':True,'validation_flow':True,
        'fixed_documentation':True,'fixed_freights':True,'payment_labels':True,'product_layout':True,'critical_fields':True,'legacy_data_preserved':True}))
finally:
    env.cr.rollback()
