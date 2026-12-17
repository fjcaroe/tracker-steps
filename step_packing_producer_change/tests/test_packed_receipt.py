from lxml import etree

from odoo import Command
from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install', 'step_packing_producer_change')
class TestPackedReceiptCorrection(TransactionCase):
    def test_keep_receipt_and_stock_trace(self):
        company = self.env.company
        company.step_fruit_inventory_enabled = True
        warehouse = self.env['stock.warehouse'].search([('company_id', '=', company.id)], limit=1)
        producer, corrected = self.env['res.partner'].create([
            {'name': name, 'is_productor': True} for name in ('QA354 productor', 'QA354 productor correcto')])
        farm, corrected_farm = self.env['step.fundo'].create([
            {'name': name, 'partner_id': owner.id, 'company_id': company.id}
            for name, owner in (('QA354 fundo', producer), ('QA354 fundo correcto', corrected))])
        species = self.env['step.especie'].create({'name': 'QA354 especie', 'type_especie': 'frutal', 'group_especie': 'fruta_h'})
        kg = self.env.ref('uom.product_uom_kgm')
        product, corrected_product = self.env['product.product'].create([
            {'name': name, 'is_storable': True, 'uom_id': kg.id, 'uom_po_id': kg.id}
            for name in ('QA354 fruta', 'QA354 fruta correcta')])
        packaging, corrected_packaging = self.env['product.packaging'].create([
            {'name': 'QA354 caja', 'product_id': item.id, 'qty': 8, 'step_packaging_group': 'export'}
            for item in (product, corrected_product)])
        tag = self.env['stock.quant.package'].create({'name': 'QA354 E', 'is_fruit_tag': True,
            'step_tag_kind': 'E', 'step_packing_result': 'export', 'step_producer_id': producer.id,
            'fundo_id': farm.id, 'especie_id': species.id, 'step_packaging_id': packaging.id})
        picking = self.env['stock.picking'].create({'partner_id': producer.id, 'picking_type_id': warehouse.in_type_id.id,
            'location_id': warehouse.in_type_id.default_location_src_id.id, 'location_dest_id': warehouse.lot_stock_id.id,
            'step_fruit_reception_kind': 'packed', 'fruit_fundo_id': farm.id, 'fruit_species_id': species.id,
            'fruit_guide_number': '41', 'step_fruit_gross_kg': 80, 'fruit_tag_line_ids': [Command.create({
                'tag_number': tag.name, 'package_id': tag.id, 'product_id': product.id,
                'packaging_id': packaging.id, 'quantity': 80, 'box_count': 10, 'kilos': 80, 'gross_kg': 80, 'uom_id': kg.id,
            })]})
        picking.action_prepare_fruit_stock()
        picking.button_validate()
        self.assertEqual(picking.state, 'done')
        self.assertFalse(tag.quant_ids.owner_id)
        original = picking.move_line_ids.read(['product_id', 'quantity', 'owner_id', 'result_package_id'])
        form = etree.fromstring(picking.get_view(view_type='form')['arch'])
        self.assertTrue(form.xpath('//button[@name="action_step_correct_packed_receipt"]'))
        action = picking.action_step_correct_packed_receipt()
        stale = self.env[action['res_model']].browse(picking.action_step_correct_packed_receipt()['res_id'])
        correction = self.env[action['res_model']].browse(action['res_id'])
        correction.write({'producer_id': corrected.id, 'fundo_id': corrected_farm.id,
            'guide_number': '42', 'reason': 'QA354 guía y detalle corregidos'})
        correction.line_ids.write({'fundo_id': corrected_farm.id, 'product_id': corrected_product.id,
                                   'packaging_id': corrected_packaging.id})
        correction.action_apply()
        self.assertEqual(picking.partner_id, corrected)
        self.assertEqual(picking.fruit_guide_number, '42')
        self.assertEqual(tag.fundo_id, corrected_farm)
        self.assertEqual(tag.step_tag_line_ids.product_id, corrected_product)
        self.assertEqual(tag.step_packaging_id, corrected_packaging)
        self.assertEqual(tag.step_actual_kg, 80)
        self.assertEqual(tag.box_count, 10)
        self.assertFalse(tag.quant_ids.owner_id)
        self.assertEqual(tag.quant_ids.filtered('quantity').product_id, corrected_product)
        self.assertEqual(picking.step_product_correction_count, 2)
        self.assertEqual(picking.move_line_ids.read(['product_id', 'quantity', 'owner_id', 'result_package_id']), original)
        stale.reason = 'QA354 intento anterior'
        with self.assertRaises(UserError):
            stale.action_apply()
