from lxml import etree

from odoo import Command, fields
from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install', 'step_packing_producer_change')
class TestPackedToProcess(TransactionCase):
    def test_conversion_keeps_original_commercial_receipt(self):
        company = self.env.company
        company.step_fruit_inventory_enabled = True
        warehouse = self.env['stock.warehouse'].search([('company_id', '=', company.id)], limit=1)
        producer = self.env['res.partner'].create({'name': 'QA393 productor', 'is_productor': True})
        farm = self.env['step.fundo'].create({'name': 'QA393 fundo', 'partner_id': producer.id, 'company_id': company.id})
        species = self.env['step.especie'].create({'name': 'QA393 especie', 'type_especie': 'frutal', 'group_especie': 'fruta_h'})
        group = self.env['step.grupo.variedad'].create({'name': 'QA393 grupo', 'especie_id': species.id})
        variety = self.env['step.variedad'].create({'name': 'QA393 variedad', 'cod_variedad': 'QA393',
            'especie_id': species.id, 'grupo_variedad_id': group.id})
        kg = self.env.ref('uom.product_uom_kgm')
        source, target = self.env['product.product'].create([
            {'name': name, 'is_storable': True, 'uom_id': kg.id, 'uom_po_id': kg.id,
             'step_export_species_id': species.id, 'tracking': 'lot', 'standard_price': 0}
            for name in ('QA393 E', 'QA393 C')])
        export_pack, bulk_pack = self.env['product.packaging'].create([
            {'name': name, 'product_id': product.id, 'qty': 8, 'step_packaging_group': kind}
            for name, product, kind in (('QA393 E caja', source, 'export'), ('QA393 granel', target, 'harvest'))])
        rows = []
        for folio in ('QA393 E1', 'QA393 E2'):
            lot = self.env['stock.lot'].create({'name': folio, 'product_id': source.id, 'company_id': company.id})
            tag = self.env['stock.quant.package'].create({'name': folio, 'is_fruit_tag': True, 'step_tag_kind': 'E',
                'step_packing_result': 'export', 'step_producer_id': producer.id,
                'fundo_id': farm.id, 'especie_id': species.id, 'variedad_id': variety.id,
                'step_packaging_id': export_pack.id})
            rows.append(Command.create({'tag_number': folio, 'package_id': tag.id, 'product_id': source.id,
                'stock_lot_id': lot.id, 'packaging_id': export_pack.id, 'quantity': 80, 'box_count': 10,
                'kilos': 80, 'gross_kg': 80, 'uom_id': kg.id, 'variety_id': variety.id}))
        reception = self.env['stock.picking'].create({'partner_id': producer.id, 'picking_type_id': warehouse.in_type_id.id,
            'location_id': warehouse.in_type_id.default_location_src_id.id, 'location_dest_id': warehouse.lot_stock_id.id,
            'step_fruit_reception_kind': 'packed', 'fruit_fundo_id': farm.id, 'fruit_species_id': species.id,
            'fruit_guide_number': '393', 'step_fruit_gross_kg': 160, 'fruit_tag_line_ids': rows})
        reception.action_prepare_fruit_stock()
        reception.button_validate()
        self.assertEqual(reception.state, 'done')
        dates = self.env['step.packed.receipt.correction'].browse(reception.action_step_correct_packed_receipt()['res_id'])
        dates.write({'scheduled_date': '2001-06-05 14:05:00', 'date_done': '2001-06-06 15:06:00',
                     'reason': 'QA393 fechas de origen'})
        dates.action_apply()
        old_rows = reception.fruit_tag_line_ids.sorted('id').read(['package_id', 'product_id', 'box_count', 'kilos'])
        old_moves = reception.move_line_ids.sorted('id').read(['product_id', 'quantity', 'result_package_id', 'lot_id'])
        self.assertTrue(etree.fromstring(reception.get_view(view_type='form')['arch']).xpath(
            '//button[@name="action_step_convert_packed"]'))
        action = reception.action_step_convert_packed()
        wizard = self.env[action['res_model']].browse(action['res_id'])
        stale = self.env[action['res_model']].browse(reception.action_step_convert_packed()['res_id'])
        for entry in wizard | stale:
            entry.write({'product_id': target.id, 'packaging_id': bulk_pack.id, 'reason': 'QA393 conversión'})
            entry.line_ids[:1].selected = True
        original = wizard.line_ids.filtered('selected').receipt_line_id.package_id
        untouched = reception.fruit_tag_line_ids.package_id - original
        action = wizard.action_apply()
        bulk = self.env['stock.picking'].browse(action['res_id'])
        converted = bulk.fruit_tag_line_ids.package_id
        self.assertEqual(bulk.state, 'done')
        self.assertEqual(bulk.step_packed_conversion_of_id, reception)
        self.assertEqual(bulk.step_fruit_reception_kind, 'process')
        self.assertEqual(bulk.fruit_guide_number, reception.fruit_guide_number)
        self.assertEqual(bulk.scheduled_date, reception.scheduled_date)
        self.assertEqual(bulk.date_done, reception.date_done)
        self.assertTrue(all(move.date > bulk.date_done for move in bulk.move_ids | bulk.step_packed_conversion_move_ids))
        self.assertEqual(converted.name, original.name)
        self.assertEqual(converted.step_process_reception_id, bulk)
        self.assertEqual(converted.step_tag_kind, 'C')
        self.assertEqual(converted.step_tag_state, 'validated')
        self.assertEqual(converted.step_tag_line_ids.source_package_id, original)
        self.assertEqual(converted.step_actual_kg, 80)
        self.assertEqual(converted.step_actual_boxes, 10)
        self.assertEqual(converted.quant_ids.filtered('quantity').product_id, target)
        self.assertFalse(converted.quant_ids.filtered('quantity').owner_id)
        self.assertEqual(converted.quant_ids.filtered('quantity').quantity, 80)
        self.assertFalse(original.quant_ids.filtered('quantity'))
        self.assertEqual(original.step_tag_state, 'repalletized')
        self.assertEqual(untouched.quant_ids.filtered('quantity').quantity, 80)
        self.assertEqual(reception.fruit_tag_line_ids.sorted('id').read(['package_id', 'product_id', 'box_count', 'kilos']), old_rows)
        self.assertEqual(reception.move_line_ids.sorted('id').read(['product_id', 'quantity', 'result_package_id', 'lot_id']), old_moves)
        with self.assertRaises(UserError):
            stale.action_apply()
        prices = self.env['product.pricelist'].create({
            'name': 'QA393 precios', 'step_advance_price': True, 'currency_id': company.currency_id.id,
            'step_advance_company_ids': [Command.set(company.ids)],
        })
        day = fields.Date.context_today(reception, timestamp=reception.scheduled_date)
        reader = self.env['step.producer.advance.prepare'].create({
            'company_id': company.id, 'basis': 'received', 'date_from': day, 'date_to': day,
            'species_ids': [Command.set(species.ids)], 'net_due': day, 'vat_due': day,
            'pricelist_id': prices.id,
        })
        self.assertIn(reception, reader._receipt_sources())
        self.assertNotIn(bulk, reader._receipt_sources())
        commercial = reader._received_rows(reception)
        self.assertEqual({row['tag_id'] for row in commercial}, set(reception.fruit_tag_line_ids.package_id.ids))
        self.assertEqual({row['priced_product_id'] for row in commercial}, {source.id})
        self.assertEqual(sum(row['quantity'] for row in commercial), 160)

        # Monthly fruit purchases follow the physical conversion, while the
        # earlier advance still identifies the receipt where the fruit arrived.
        from odoo.addons.step_packing_producer_change.models.packed_to_process import _MONTHLY_RECEIPTS
        monthly_reader = reader.with_context(_step_monthly_conversion=_MONTHLY_RECEIPTS)
        monthly_receipts = monthly_reader._receipt_sources()
        self.assertIn(bulk, monthly_receipts)
        rows = monthly_reader._received_rows(monthly_receipts)
        self.assertEqual({row['tag_id'] for row in rows}, {untouched.id, converted.id})
        self.assertEqual(sum(row['quantity'] for row in rows), 160)
        self.assertEqual(next(row['receipt_id'] for row in rows if row['tag_id'] == converted.id), bulk.id)
        self.assertEqual(original._step_converted_raw_tags(company), converted)
        self.assertEqual(self.env['purchase.order']._step_conversion_origins(company, converted).ids, original.ids)
        monthly_reader.basis = 'packed_received'
        self.assertEqual({row['tag_id'] for row in monthly_reader._source_rows()}, {untouched.id})
