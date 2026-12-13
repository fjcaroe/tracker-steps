"""T85/T86 installed origin, effective forms, workflow and native exports; rollback."""
import importlib
import json
from pathlib import Path
from types import SimpleNamespace
from lxml import etree
from odoo.addons.step_export_document_revision.tests.test_documents import DocumentCase

try:
    for name, version in EXPECTED.items():
        module = env['ir.module.module'].search([('name', '=', name)])
        assert module.state == 'installed' and module.latest_version == version
        assert Path(importlib.import_module('odoo.addons.' + name).__file__).resolve().parent == Path(ROOT)/name
    order = env['sale.order']
    is_copy = env.cr.dbname.startswith('MANAGEMENT_QA_')
    assert env.ref('step_export.action_export_packing_list').res_model == 'step.export.packing.list'
    for model in ('sale.order', 'step.export.packing.list', 'step.packing.production'):
        tree = etree.fromstring(env[model].get_view(view_type='form')['arch'].encode())
        assert tree.tag == 'form'
        if model == 'step.packing.production': assert tree.xpath('.//field[@name="date"]')
    document_version = tuple(map(int, EXPECTED['step_export_document_revision'].split('.')))
    if document_version >= (18, 0, 1, 0, 2):
        sale_menu = env.ref('step_export.menu_step_export_sale_orders')
        mode_master = env.ref('step_export.action_step_export_sale_mode')
        pack_master = env.ref('step_export.action_step_export_packaging')
        assert sale_menu.action.res_model == 'sale.order'
        form_id = next(view_id for view_id, kind in sale_menu.action.views if kind == 'form')
        tree = etree.fromstring(order.get_view(view_id=form_id, view_type='form')['arch'])
        mode, = tree.xpath(".//field[@name='step_export_sale_mode_id']")
        pack_nodes = tree.xpath(".//field[@name='order_line']//field[@name='product_packaging_id']")
        assert len(pack_nodes) >= 2
        assert order._fields['step_export_sale_mode_id'].comodel_name == mode_master.res_model
        assert order.order_line._fields['product_packaging_id'].comodel_name == pack_master.res_model
        assert 'step_export.view_step_export_sale_mode_form' in mode.get('context') and 'parent_of' in mode.get('domain')
        assert all('step_export.view_step_export_packaging_form' in node.get('context') for node in pack_nodes)
        if document_version >= (18, 0, 1, 0, 3):
            assert all('parent_of' in node.get('domain') and 'step_export_kg_per_box' in node.get('domain')
                       for node in pack_nodes)
            assert sale_menu.action.views[0][1] == 'list'
            assert form_id == env.ref('step_export_document_revision.export_note_form').id
            assert all("'step_packaging_group', '=', 'export'" in node.get('domain') and
                       'product.product_packaging' not in node.get('context') for node in pack_nodes)
            assert env.ref('step_export.view_step_export_packaging_list') in pack_master.view_ids.view_id
        print('MANAGEMENT_REGISTRY_OK ' + json.dumps({'ticket': 210, 'menu': True, 'masters': True, 'form': True}))
        if document_version >= (18, 0, 1, 0, 4):
            columns = tree.xpath(".//field[@name='order_line']/list/field/@name")
            assert columns.index('step_export_caliber_id') == columns.index('product_packaging_id') + 1
            assert tree.xpath(".//field[@name='order_line']/form//field[@name='step_export_caliber_id']")
            caliber = order.order_line._fields['step_export_caliber_id']
            assert caliber.comodel_name == 'step.management.fruit.caliber' and caliber.check_company
            print('MANAGEMENT_REGISTRY_OK ' + json.dumps({'ticket': 273, 'menu': True,
                'caliber_after_packaging': True, 'native_master': True}))
        if document_version >= (18, 0, 1, 0, 5):
            issue, = tree.xpath(".//field[@name='step_export_issue_date']")
            assert issue.getnext().get('name') == 'validity_date'
            assert issue.get('required') == '1' and not issue.get('readonly')
            assert tree.xpath(".//field[@name='treasury_due_date']")
            assert not etree.fromstring(order.get_view(view_type='form')['arch']).xpath(
                ".//field[@name='step_export_issue_date']")
            print('MANAGEMENT_REGISTRY_OK ' + json.dumps({'ticket': 317, 'menu': True,
                'editable_issue_date': True, 'treasury_due_date': True}))
    if is_copy:
        order, packing = DocumentCase.sample(SimpleNamespace(env=env))
        order.step_price_kg = True
        assert order.amount_total == 150 and order.order_line._prepare_invoice_line()['price_unit'] == 15
        assert packing._document_rows()[0][5:8] == [10, 50, 53]
        assert packing.kg_qty == 50
        assert order.order_line.step_document_uom_id == order.order_line.product_id.uom_id
        reports = order.env['ir.actions.report']
        for report, record, filename in [('step_sale_export_report.proforma', order, 'proforma'),
            ('step_export_document_revision.commercial_invoice', order, 'invoice'),
            ('step_export.action_report_export_packing_list', packing, 'packing')]:
            pdf, _ = reports._render_qweb_pdf(report, record.ids)
            assert pdf.startswith(b'%PDF') and len(pdf) > 5000
            Path(OUTPUT, filename + '-preview.pdf').write_bytes(pdf)
        Path(OUTPUT, 'packing-preview.xlsx').write_bytes(packing._document_xlsx())
    print('MANAGEMENT_REGISTRY_OK ' + json.dumps({'tickets':[85,86], 'versions': EXPECTED,
        'forms':True, 'pricing':is_copy, 'invoice_values':is_copy, 'net_weight_form':True,
        'unit_from_product':is_copy, 'pdf':is_copy, 'xlsx':is_copy}))
finally:
    env.cr.rollback()
