from lxml import etree
from odoo import Command, fields
from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install', 'step_packing_producer_change')
class TestPackedReceiptCancel(TransactionCase):
    def test_cancel_native_packed_receipt(self):
        company = self.env.company
        company.step_fruit_inventory_enabled = True
        warehouse = self.env['stock.warehouse'].search([('company_id', '=', company.id)], limit=1)
        producer = self.env['res.partner'].create({'name': 'QA399 productor', 'is_productor': True})
        farm = self.env['step.fundo'].create({'name': 'QA399 fundo', 'partner_id': producer.id, 'company_id': company.id})
        species = self.env['step.especie'].create({'name': 'QA399 especie', 'type_especie': 'frutal', 'group_especie': 'fruta_h'})
        kg = self.env.ref('uom.product_uom_kgm')
        product = self.env['product.product'].create({'name': 'QA399 fruta', 'is_storable': True,
            'uom_id': kg.id, 'uom_po_id': kg.id, 'standard_price': 0})
        packaging = self.env['product.packaging'].create({'name': 'QA399 caja', 'product_id': product.id,
            'qty': 8, 'step_packaging_group': 'export'})
        tag = self.env['stock.quant.package'].create({'name': 'QA399 E', 'is_fruit_tag': True,
            'step_tag_kind': 'E', 'step_packing_result': 'export', 'step_producer_id': producer.id,
            'fundo_id': farm.id, 'especie_id': species.id, 'step_packaging_id': packaging.id})
        receipt = self.env['stock.picking'].create({'partner_id': producer.id, 'picking_type_id': warehouse.in_type_id.id,
            'location_id': warehouse.in_type_id.default_location_src_id.id, 'location_dest_id': warehouse.lot_stock_id.id,
            'step_fruit_reception_kind': 'packed', 'fruit_fundo_id': farm.id, 'fruit_species_id': species.id,
            'fruit_guide_number': 'QA399', 'step_fruit_gross_kg': 80, 'fruit_tag_line_ids': [Command.create({
                'tag_number': tag.name, 'package_id': tag.id, 'product_id': product.id, 'packaging_id': packaging.id,
                'quantity': 80, 'box_count': 10, 'kilos': 80, 'gross_kg': 80, 'uom_id': kg.id})]})
        receipt.action_prepare_fruit_stock()
        receipt.button_validate()
        old = receipt.move_line_ids.read(['quantity', 'product_id', 'owner_id', 'result_package_id'])
        view = etree.fromstring(receipt.get_view(view_type='form')['arch'])
        self.assertTrue(view.xpath('//button[@name="action_step_cancel_packed_receipt"]'))
        action = receipt.action_step_cancel_packed_receipt()
        wizard = self.env[action['res_model']].with_context(action['context']).create({'reason': 'QA399 duplicado'})
        wizard.action_apply()
        reversal = receipt.step_fruit_reversal_id
        self.assertEqual(receipt.state, 'done')
        self.assertEqual(reversal.return_id, receipt)
        self.assertEqual(reversal.state, 'done')
        self.assertEqual(reversal.move_ids.origin_returned_move_id, receipt.move_ids)
        self.assertEqual(tag.step_tag_state, 'void')
        self.assertFalse(tag.quant_ids.filtered(lambda q: q.quantity or q.reserved_quantity))
        self.assertEqual(receipt.move_line_ids.read(['quantity', 'product_id', 'owner_id', 'result_package_id']), old)
        day = fields.Date.context_today(receipt)
        reader = self.env['step.producer.advance.prepare'].new({'company_id': company.id, 'basis': 'received',
            'date_from': day, 'date_to': day, 'species_ids': [Command.set(species.ids)]})
        self.assertNotIn(receipt, reader._receipt_sources())
        with self.assertRaises(UserError):
            wizard.action_apply()
