from datetime import date
import io
import zipfile
from lxml import etree
from odoo import Command, fields
from odoo.exceptions import ValidationError, UserError, AccessError
from odoo.tests import Form
from odoo.tests.common import TransactionCase, tagged, new_test_user
from odoo.tools import format_date


@tagged('post_install', '-at_install')
class DocumentCase(TransactionCase):
    def sample(self):
        company = self.env['res.company'].create({'name': 'QA Document Exporter',
            'currency_id': self.env.ref('base.USD').id, 'country_id': self.env.ref('base.cl').id, 'step_export_sale_format': True})
        env = self.env(context=dict(self.env.context, allowed_company_ids=company.ids, chart_template_load=True,
                                    tracking_disable=True, mail_create_nosubscribe=True))
        env['ir.sequence'].create({'name': 'QA Packing Lists', 'code': 'step.export.packing.list',
            'prefix': 'QA-PL/', 'padding': 4, 'company_id': company.id})
        partner = env['res.partner'].create({'name': 'QA Document Importer', 'lang': 'es_CL', 'cod_csg': 'QA-CSG'})
        product = env['product.product'].create({'name': 'QA Export Fruit', 'type': 'consu',
            'step_export_enabled': True, 'weight': 5, 'is_fruta': True})
        packaging = env['product.packaging'].create({'name': 'QA 5 kg box', 'product_id': product.id,
            'qty': 1, 'step_export_kg_per_box': 5, 'step_packaging_group': 'export'})
        order = env['sale.order'].create({'partner_id': partner.id, 'company_id': company.id,
            'step_export_sale': True, 'order_line': [Command.create({'product_id': product.id,
                'product_uom_qty': 10, 'product_packaging_id': packaging.id, 'price_unit': 3, 'tax_id': [Command.clear()]})]})
        shipment = env['step.export.export'].create({'name': 'QA Document Shipment', 'shipment_number': 'QA-DOC-85', 'receiver_id': partner.id,
            'company_id': company.id, 'booking': 'QA BOOKING', 'departure_date': '2026-11-01', 'arrival_date': '2026-12-01',
            'line_ids': [Command.create({'product_id': product.id, 'pallet_qty': 1, 'boxes_per_pallet': 10, 'kg_per_box': 5})]})
        order.step_export_shipment_id = shipment
        guide = env['step.dispatch.guide'].create({'external_folio': 'QA-DOC-85', 'partner_id': partner.id,
            'company_id': company.id, 'origin_address': 'QA Origin', 'destination_address': 'QA Destination',
            'carrier_id': partner.id, 'truck_plate': 'QA0085', 'step_export_shipment_id': shipment.id})
        plant = env['res.partner'].create({'name': 'QA Packing Plant', 'step_packing_csp': 'QA-CSP'})
        ot = env['step.packing.production'].create({'company_id': company.id, 'date': '2026-10-15', 'packing_partner_id': plant.id})
        tag = env['stock.quant.package'].create({'name': 'QA-PALLET-85', 'is_fruit_tag': True, 'step_tag_kind': 'E',
            'step_producer_id': partner.id, 'owner_id': partner.id, 'box_count': 10,
            'step_packing_production_id': ot.id, 'step_export_gross_kg': 53, 'step_export_thermos': 'QA-T85',
            'step_tag_line_ids': [Command.create({'product_id': product.id, 'producer_id': partner.id,
                'quantity': 10, 'kilos': 50})]})
        shipment.tag_ids = tag
        packing = env['step.export.packing.list'].create({'shipment_id': shipment.id, 'guide_id': guide.id, 'tag_ids': [Command.set(tag.ids)]})
        return order, packing

    def test_box_and_kg_tax_discount_and_standard_invoice(self):
        order, _ = self.sample(); line = order.order_line
        self.assertFalse(order.step_price_kg); self.assertEqual(line.step_document_kg, 50)
        self.assertEqual(order.amount_total, 30)
        order.step_price_kg = True; self.assertEqual(order.amount_total, 150)
        group = order.env['account.tax.group'].create({'name': 'QA VAT', 'company_id': order.company_id.id})
        tax = order.env['account.tax'].create({'name': 'QA VAT', 'amount': 19, 'type_tax_use': 'sale',
            'tax_group_id': group.id, 'country_id': self.env.ref('base.cl').id})
        line.write({'tax_id': [Command.set(tax.ids)], 'discount': 10})
        self.assertAlmostEqual(line.price_subtotal, 135); self.assertAlmostEqual(order.amount_total, 160.65)
        vals = line._prepare_invoice_line(); self.assertEqual(vals['price_unit'], 15)
        self.assertEqual(vals['discount'], 10)
        line.product_packaging_id.step_export_kg_per_box = 8
        self.assertEqual(line.step_document_kg, 50); self.assertEqual(line._prepare_invoice_line()['price_unit'], 15)
        self.assertEqual(line.product_uom_qty, 10)
        line.product_id.invoice_policy = 'order'
        order.state = 'sale'
        self.assertAlmostEqual(line.untaxed_amount_to_invoice, 135)

    def test_legacy_opt_in_and_confirmed_mode_lock(self):
        order, _ = self.sample()
        order.step_box_pricing = False
        line = order.order_line; line.write({'product_uom_qty': 50, 'step_export_boxes': 10, 'price_unit': 3})
        self.assertEqual(order.amount_total, 150)
        order.action_apply_box_pricing(); self.assertEqual(line.product_uom_qty, 10); self.assertEqual(order.amount_total, 30)
        order.state = 'sale'
        with self.assertRaises(UserError), self.cr.savepoint(): order.step_price_kg = True

    def test_missing_packaging_and_wrong_product_rejected(self):
        order, _ = self.sample()
        order.step_price_kg = True
        with self.assertRaises(ValidationError), self.cr.savepoint(): order.order_line.product_packaging_id = False

    def test_sale_note_uses_native_masters_with_box_quantity(self):
        order, _ = self.sample()
        env = order.env
        product = order.order_line.product_id
        package = order.order_line.product_packaging_id
        package.write({'qty': 1.5, 'step_export_kg_per_box': 1.5, 'sales': True,
                       'company_id': order.company_id.id})
        branch = env['res.company'].create({'name': 'QA Export Branch', 'parent_id': order.company_id.id})
        foreign = self.env['res.company'].create({'name': 'QA Other Exporter'})
        modes = env['step.export.sale.mode']
        mode = modes.create({'name': 'QA Parent Sale Mode', 'company_id': order.company_id.id})
        foreign_mode = modes.create({'name': 'QA Foreign Sale Mode', 'company_id': foreign.id})
        scoped = env(context={**env.context, 'allowed_company_ids': branch.ids, 'default_step_export_sale': True})
        scoped['product.packaging'].create({'name': 'QA No weight', 'product_id': product.id,
            'sales': True, 'company_id': branch.id, 'step_packaging_group': 'export'})
        scoped['product.packaging'].create({'name': 'QA Native Pack', 'product_id': product.id,
            'sales': True, 'company_id': branch.id, 'step_export_kg_per_box': 1.5})
        note = scoped['sale.order'].create({
            'partner_id': order.partner_id.id,
            'step_export_sale_mode_id': mode.id,
            'order_line': [Command.create({'product_id': product.id, 'product_uom_qty': 100,
                'price_unit': 5, 'tax_id': [Command.clear()]})],
        })
        line = note.order_line
        self.assertEqual(note.company_id, branch)
        self.assertEqual(note.step_export_sale_mode_id, mode)
        self.assertEqual(line.product_packaging_id, package)
        self.assertEqual(line.step_document_kg, 150)
        self.assertEqual(note.amount_total, 500)
        self.assertIsNone(line._onchange_product_packaging_id())
        with self.assertRaises(UserError), self.cr.savepoint():
            note.step_export_sale_mode_id = foreign_mode
        foreign_package = env['product.packaging'].create({'name': 'QA Foreign Packaging',
            'product_id': product.id, 'step_export_kg_per_box': 1.5, 'sales': True, 'company_id': foreign.id})
        with self.assertRaises(UserError), self.cr.savepoint():
            line.product_packaging_id = foreign_package
        alternative = scoped['product.packaging'].create({
            'name': 'QA Alternative', 'product_id': product.id, 'sales': True,
            'qty': 1.5, 'step_export_kg_per_box': 2, 'company_id': branch.id, 'step_packaging_group': 'export',
        })
        line.product_packaging_id = alternative
        line.product_uom_qty = 101
        self.assertEqual(line.product_packaging_id, alternative)
        self.assertEqual(line.step_document_kg, 202)

        action = env.ref('step_export.action_export_sale_orders')
        form_id = dict((kind, view_id) for view_id, kind in action.views)['form']
        tree = etree.fromstring(note.get_view(view_id=form_id, view_type='form')['arch'])
        selector, = tree.xpath(".//field[@name='step_export_sale_mode_id']")
        self.assertIn("parent_of", selector.get('domain'))
        for node in tree.xpath(".//field[@name='order_line']//field[@name='product_packaging_id']"):
            self.assertIn('step_export.view_step_export_packaging_form', node.get('context'))
            self.assertNotIn('product.product_packaging', node.get('context'))
            self.assertIn("'company_id', 'parent_of', parent.company_id", node.get('domain'))
            self.assertIn('step_export_kg_per_box', node.get('domain'))
            self.assertIn("('step_packaging_group', '=', 'export')", node.get('domain'))

    def test_english_documents_and_no_accounting_side_effects(self):
        order, _ = self.sample(); reports = order.env['ir.actions.report']
        count = order.env['account.move'].search_count([])
        for name, title in [('step_sale_export_report.proforma', b'PROFORMA'),
                            ('step_export_document_revision.commercial_invoice', b'INVOICE')]:
            html, _ = reports._render_qweb_html(name, order.ids)
            self.assertIn(title, html); self.assertIn(b'Product details', html); self.assertIn(b'Customer:', html)
            self.assertNotIn(b'Detalle de producto', html)
        self.assertEqual(order.env['account.move'].search_count([]), count)
        self.assertEqual(order.action_print_export_invoice()['report_name'], 'step_export_document_revision.commercial_invoice')

    def test_export_issue_date_and_treasury_default(self):
        sample, _ = self.sample()
        orders = sample.env['sale.order'].with_context(default_step_export_sale=True, tz='America/Santiago')
        form_view = sample.env.ref('step_export_document_revision.export_note_form')
        issue_date = date(2023, 4, 12)
        expiry = date(2027, 1, 18)
        form = Form(orders, view=form_view)
        form.partner_id = sample.partner_id
        self.assertEqual(form.step_export_issue_date, fields.Date.context_today(orders))
        form.step_export_issue_date = issue_date
        form.validity_date = expiry
        order = form.save()
        self.assertEqual(order.step_export_issue_date, issue_date)
        order.date_order = '2026-12-13 18:00:00'
        self.assertEqual(order.step_export_issue_date, issue_date)
        if 'treasury_due_date' in order._fields:
            self.assertEqual(order.treasury_due_date, expiry)
            override = date(2027, 2, 2)
            with Form(order, view=form_view) as edit:
                edit.treasury_due_date = override
            self.assertEqual(order.treasury_due_date, override)
        formatted = format_date(order.env, issue_date, lang_code='en_US').encode()
        report, _ = order.env['ir.actions.report']._render_qweb_html('step_sale_export_report.proforma', order.ids)
        self.assertIn(formatted, report)
        order.step_export_issue_date_value = False
        self.assertEqual(order.step_export_issue_date, date(2026, 12, 13))

    def test_export_line_caliber_uses_the_company_master(self):
        order, _ = self.sample()
        editor = new_test_user(order.env, login='qa-doc-caliber',
            groups='sales_team.group_sale_salesman,product.group_stock_packaging',
            company_id=order.company_id.id, company_ids=[Command.set(order.company_id.ids)])
        order.user_id = editor
        line = order.order_line
        group = order.env['step.management.caliber.group'].create({'name': 'QA Calibres', 'code': 'QA273'})
        caliber = order.env['step.management.fruit.caliber'].create({
            'name': 'QA 18 mm', 'code': 'QA273-18', 'group_id': group.id})
        foreign_env = self.env
        other_group = foreign_env['step.management.caliber.group'].create({'name': 'QA Calibres', 'code': 'QA273'})
        other = foreign_env['step.management.fruit.caliber'].create({
            'name': 'QA 20 mm ajeno', 'code': 'QA273-20', 'group_id': other_group.id})
        self.assertFalse(line.step_export_caliber_id)
        self.assertEqual(caliber.with_user(editor).name_search('QA 18 mm'), [(caliber.id, caliber.display_name)])
        self.assertFalse(caliber.with_user(editor).name_search('QA 20 mm ajeno'))

        line.with_user(editor).write({'step_export_caliber_id': caliber.id})
        self.assertEqual(line.step_export_caliber_id, caliber)
        self.assertEqual((line.product_uom_qty, line.step_document_kg, order.amount_untaxed), (10, 50, 30))
        with self.assertRaises(UserError), self.cr.savepoint():
            line.with_user(editor).write({'step_export_caliber_id': other.id})

        action = order.env.ref('step_export.action_export_sale_orders')
        form_id = dict((kind, view_id) for view_id, kind in action.views)['form']
        tree = etree.fromstring(order.with_user(editor).get_view(view_id=form_id, view_type='form')['arch'])
        fields = tree.xpath(".//field[@name='order_line']/list/field/@name")
        self.assertEqual(fields.index('step_export_caliber_id'), fields.index('product_packaging_id') + 1)
        self.assertTrue(tree.xpath(".//field[@name='order_line']/form//field[@name='step_export_caliber_id']"))
        ordinary = order.with_user(editor).get_view(view_id=order.env.ref('sale.view_order_form').id, view_type='form')
        self.assertNotIn('step_export_caliber_id', ordinary['arch'])

    def test_packing_pdf_excel_parity_and_no_formulas(self):
        _, packing = self.sample(); rows = packing._document_rows()
        self.assertEqual(rows[0][0], 'QA-CSP'); self.assertEqual(rows[0][3], '2026-10-15')
        self.assertEqual(rows[0][4], 'QA-CSG'); self.assertEqual(rows[0][5:8], [10, 50, 53])
        self.assertEqual(packing.kg_qty, 50)
        packing.shipment_id.write({'origin_port': 'QA departure', 'destination_port': 'QA arrival'})
        header = dict(packing._document_header())
        self.assertEqual(header['POD'], 'QA departure'); self.assertEqual(header['POL'], 'QA arrival')
        self.assertEqual(header['TOTAL BOXES'], 10); self.assertEqual(header['NET WEIGHT'], 50)
        self.assertEqual(header['INVOICE'], packing.shipment_id.sale_order_ids.export_document_number)
        packing.tag_ids.step_export_thermos = '=1+1'
        book = zipfile.ZipFile(io.BytesIO(packing._document_xlsx()))
        xml = book.read('xl/worksheets/sheet1.xml')
        self.assertNotIn(b'<f>', xml); self.assertIn(b'QA-CSG', book.read('xl/sharedStrings.xml'))
        html, _ = packing.env['ir.actions.report']._render_qweb_html('step_export.action_report_export_packing_list', packing.ids)
        self.assertIn(b'QA-CSP', html); self.assertIn(b'GROSS WEIGHT', html)

    def test_forms_and_cross_company_permissions(self):
        order, packing = self.sample()
        user = new_test_user(order.env, login='qa-doc-operator', groups='sales_team.group_sale_salesman,stock.group_stock_user',
            company_id=order.company_id.id, company_ids=[Command.set(order.company_id.ids)])
        order.user_id = user
        tree = etree.fromstring(order.with_user(user).get_view(view_type='form')['arch'].encode())
        self.assertTrue(tree.xpath('.//button[@name="action_print_export_invoice"]'))
        self.assertTrue(tree.xpath('.//field[@name="step_price_kg"]'))
        fields = tree.xpath('.//field[@name="order_line"]/list/field/@name')
        self.assertLess(fields.index('product_packaging_id'), fields.index('step_document_uom_id'))
        self.assertLess(fields.index('step_document_uom_id'), fields.index('step_document_kg'))
        packing.with_user(user)._document_xlsx()
        other = new_test_user(self.env, login='qa-doc-other', groups='sales_team.group_sale_salesman,stock.group_stock_user',
            company_id=self.env.company.id, company_ids=[Command.set(self.env.company.ids)])
        with self.assertRaises(AccessError): packing.with_user(other).action_export_excel()
