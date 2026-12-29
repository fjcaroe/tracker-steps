from datetime import timedelta

from lxml import etree

from odoo import Command
from odoo.exceptions import UserError, ValidationError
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
        wizard_model = self.env[action['res_model']]
        stale_dates = wizard_model.browse(picking.action_step_correct_packed_receipt()['res_id'])
        dates = wizard_model.browse(action['res_id'])
        self.assertEqual(dates.scheduled_date, picking.scheduled_date)
        self.assertEqual(dates.date_done, picking.date_done)
        wizard_form = etree.fromstring(dates.get_view(view_type='form')['arch'])
        for name in ('scheduled_date', 'date_done'):
            self.assertTrue(wizard_form.xpath(f'//field[@name="{name}"]'))
        history = picking.move_line_ids.read(['date', 'product_id', 'quantity', 'owner_id'])
        quants = tag.quant_ids.read(['in_date', 'quantity', 'product_id', 'owner_id'])
        new_planned = dates.scheduled_date - timedelta(days=2)
        new_done = dates.date_done - timedelta(days=1)
        dates.write({'scheduled_date': new_planned, 'date_done': new_done, 'reason': 'QA390 fechas'})
        dates.action_apply()
        self.assertEqual(picking.scheduled_date, new_planned)
        self.assertEqual(picking.date_done, new_done)
        self.assertEqual(picking.move_line_ids.read(['date', 'product_id', 'quantity', 'owner_id']), history)
        self.assertEqual(tag.quant_ids.read(['in_date', 'quantity', 'product_id', 'owner_id']), quants)
        self.assertFalse(picking.step_product_correction_count)
        self.assertTrue(any('QA390 fechas' in message.body and 'Fecha efectiva' in message.body
                            for message in picking.message_ids))
        stale_dates.reason = 'QA390 fecha antigua'
        with self.assertRaises(UserError):
            stale_dates.action_apply()
        clear = wizard_model.browse(picking.action_step_correct_packed_receipt()['res_id'])
        clear.write({'date_done': False, 'reason': 'QA390 fecha vacía'})
        with self.assertRaises(ValidationError):
            clear.action_apply()
        # An older receipt may have no packaging on its stored tag row.
        # It can still open the wizard and correct its header dates.
        row = picking.fruit_tag_line_ids
        row.flush_recordset(['packaging_id'])
        self.env.cr.execute('UPDATE step_packing_picking_tag_line SET packaging_id=NULL WHERE id=%s', [row.id])
        row.invalidate_recordset(['packaging_id'], flush=False)
        legacy = wizard_model.browse(picking.action_step_correct_packed_receipt()['res_id'])
        self.assertFalse(legacy.line_ids.packaging_id)
        legacy.write({'scheduled_date': new_planned - timedelta(hours=1), 'reason': 'QA390 fecha antigua sin embalaje'})
        legacy.action_apply()
        self.assertEqual(picking.scheduled_date, new_planned - timedelta(hours=1))
        self.assertFalse(row.packaging_id)
        self.env.cr.execute('UPDATE step_packing_picking_tag_line SET packaging_id=%s WHERE id=%s', [packaging.id, row.id])
        row.invalidate_recordset(['packaging_id'], flush=False)
        correction = wizard_model.browse(picking.action_step_correct_packed_receipt()['res_id'])
        stale = wizard_model.browse(picking.action_step_correct_packed_receipt()['res_id'])
        correction.write({'producer_id': corrected.id, 'fundo_id': corrected_farm.id,
            'guide_number': '42', 'scheduled_date': new_planned - timedelta(days=1),
            'reason': 'QA354 guía y detalle corregidos'})
        correction.line_ids.write({'fundo_id': corrected_farm.id, 'product_id': corrected_product.id,
                                   'packaging_id': corrected_packaging.id})
        correction.action_apply()
        self.assertEqual(picking.partner_id, corrected)
        self.assertEqual(picking.fruit_guide_number, '42')
        self.assertEqual(picking.scheduled_date, new_planned - timedelta(days=1))
        self.assertEqual(picking.date_done, new_done)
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
