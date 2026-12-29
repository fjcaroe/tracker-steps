import base64
from io import BytesIO
from lxml import etree
from openpyxl import Workbook
from odoo.tests import TransactionCase, tagged
from odoo.exceptions import ValidationError


@tagged('post_install', '-at_install')
class SimpleReceptionCase(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env.company.step_fruit_inventory_enabled = True
        cls.wh = cls.env['stock.warehouse'].search([('company_id', '=', cls.env.company.id)], limit=1)
        cls.producer = cls.env['res.partner'].create({'name': 'QA T120 productor', 'is_productor': True})
        cls.fundo = cls.env['step.fundo'].create({'name': 'QA T120 fundo', 'partner_id': cls.producer.id,
                                               'company_id': cls.env.company.id})
        cls.species = cls.env['step.especie'].create({'name': 'QA T120 especie', 'type_especie': 'frutal', 'group_especie': 'fruta_h'})
        kg = cls.env.ref('uom.product_uom_kgm')
        cls.product = cls.env['product.product'].create({'name': 'QA T120 fruta kg', 'is_storable': True,
                                                        'uom_id': kg.id, 'uom_po_id': kg.id})
        cls.packaging = cls.env['product.packaging'].create({'name': 'QA T120 caja 8kg',
                                                          'product_id': cls.product.id, 'qty': 8})

    def receipt(self, splits=(400,), demand=400, product=None, packaging=None):
        product = product or self.product
        packaging = packaging or self.packaging
        picking = self.env['stock.picking'].create({
            'partner_id': self.producer.id, 'picking_type_id': self.wh.in_type_id.id,
            'location_id': self.wh.in_type_id.default_location_src_id.id,
            'location_dest_id': self.wh.lot_stock_id.id, 'step_fruit_reception_kind': 'process',
            'fruit_fundo_id': self.fundo.id, 'fruit_species_id': self.species.id,
            'step_fruit_type': 'conventional', 'step_fruit_gross_kg': sum(splits)})
        move = self.env['stock.move'].create({
            'name': 'QA T120 fruta', 'picking_id': picking.id, 'product_id': product.id,
            'product_uom': product.uom_id.id, 'product_uom_qty': demand,
            'location_id': picking.location_id.id, 'location_dest_id': picking.location_dest_id.id,
            'product_packaging_id': packaging.id})
        move._action_confirm(merge=False)
        move.quantity = sum(splits) if product.uom_id == self.product.uom_id else sum(splits)/8
        for index, kilos in enumerate(splits):
            self.env['step.packing.picking.tag.line'].create({
                'picking_id': picking.id, 'tag_number': 'QA120-%s-%s' % (picking.id, index),
                'packaging_id': packaging.id, 'quantity': kilos/8, 'kilos': kilos})
        return picking

    def assert_received(self, picking):
        self.assertEqual(picking.state, 'done')
        for row in picking.fruit_tag_line_ids:
            package = row.package_id
            self.assertEqual(package.step_tag_kind, 'C')
            self.assertEqual(package.step_tag_state, 'validated')
            self.assertEqual(package.step_process_reception_id, picking)
            self.assertEqual(package.fundo_id, self.fundo)
            self.assertEqual(package.especie_id, self.species)
            self.assertEqual(package.fruit_type, 'conventional')
            self.assertEqual(package.box_count, row.quantity)
            self.assertEqual(package.step_actual_kg, row.kilos)
            self.assertEqual(package.quant_ids.owner_id, self.producer)
            self.assertAlmostEqual(sum(package.quant_ids.mapped('quantity')), package.step_tag_line_ids.quantity)
            self.assertEqual(package.step_tag_line_ids.boxes, row.quantity)
        self.assertFalse(picking.move_ids.stock_valuation_layer_ids)

    def test_row_varieties_follow_native_process_stock(self):
        group = self.env['step.grupo.variedad'].create({'name': 'QA152 grupo', 'especie_id': self.species.id})
        a, b = self.env['step.variedad'].create([
            {'name': 'QA152 A', 'cod_variedad': 'QA152-A', 'especie_id': self.species.id, 'grupo_variedad_id': group.id},
            {'name': 'QA152 B', 'cod_variedad': 'QA152-B', 'especie_id': self.species.id, 'grupo_variedad_id': group.id}])
        picking = self.receipt((160, 240))
        for row, variety in zip(picking.fruit_tag_line_ids, (a, b)):
            row.variety_id = variety
        picking.button_validate()
        self.assert_received(picking)
        for row in picking.fruit_tag_line_ids:
            self.assertEqual(row.package_id.variedad_id, row.variety_id)
        from odoo.exceptions import UserError
        with self.assertRaises(UserError):
            picking.fruit_tag_line_ids[0].variety_id = b

    def test_tag_packaging_can_identify_an_operation_without_packaging(self):
        picking = self.receipt((160, 240))
        picking.move_ids.product_packaging_id = False
        picking.button_validate()
        self.assert_received(picking)
        self.assertFalse(picking.move_ids.product_packaging_id)
        for row in picking.fruit_tag_line_ids:
            self.assertEqual(row.package_id.step_packaging_id, self.packaging)

    def test_row_variety_defaults_and_species_validation(self):
        group = self.env['step.grupo.variedad'].create({'name': 'QA152 grupo', 'especie_id': self.species.id})
        variety = self.env['step.variedad'].create({'name': 'QA152 legacy', 'cod_variedad': 'QA152-LEGACY', 'especie_id': self.species.id, 'grupo_variedad_id': group.id})
        picking = self.receipt()
        picking.fruit_variety_id = variety
        row = picking.fruit_tag_line_ids.copy({'tag_number': 'QA152 COPY'})
        self.assertFalse(row.variety_id)  # explicit copied blank remains blank
        fresh = self.env['step.packing.picking.tag.line'].create({
            'picking_id': picking.id, 'tag_number': 'QA152 NEW'})
        self.assertEqual(fresh.variety_id, variety)
        fresh.variety_id = False
        self.assertFalse(fresh._reception_variety())
        other = self.env['step.especie'].create({'name': 'QA152 otra', 'type_especie': 'frutal', 'group_especie': 'fruta_h'})
        other_group = self.env['step.grupo.variedad'].create({'name': 'QA152 otro grupo', 'especie_id': other.id})
        foreign = self.env['step.variedad'].create({'name': 'QA152 otra', 'cod_variedad': 'QA152-OTHER', 'especie_id': other.id, 'grupo_variedad_id': other_group.id})
        with self.assertRaises(ValidationError), self.cr.savepoint():
            fresh.variety_id = foreign

    def test_single_tag_validates_400kg_without_package_master(self):
        picking = self.receipt()
        self.assertFalse(picking.fruit_tag_line_ids.package_id)
        picking.button_validate()
        self.assert_received(picking)
        self.assertEqual(picking.move_ids.quantity, 400)
        self.assertEqual(picking.fruit_tag_line_ids.package_id.step_tag_line_ids.quantity, 400)

    def test_two_tags_same_product_native_stock(self):
        picking = self.receipt((160, 240))
        picking.button_validate()
        self.assert_received(picking)
        self.assertEqual(len(picking.move_ids), 1)
        self.assertEqual(len(picking.move_line_ids), 2)
        self.assertEqual(sorted(picking.move_line_ids.mapped('quantity')), [160, 240])

    def test_retry_before_done_and_revalidate_done_are_idempotent(self):
        picking = self.receipt()
        picking._prepare_process_tags()
        package = picking.fruit_tag_line_ids.package_id
        picking._prepare_process_tags()
        self.assertEqual(picking.fruit_tag_line_ids.package_id, package)
        picking.button_validate()
        picking.button_validate()
        self.assertEqual(len(package.step_tag_line_ids), 1)
        self.assertEqual(sum(package.quant_ids.mapped('quantity')), 400)

    def test_premature_legacy_validation_recovers_only_unreceived_tag(self):
        picking = self.receipt()
        row = picking.fruit_tag_line_ids
        package = self.env['stock.quant.package'].create({
            'name': row.tag_number, 'is_fruit_tag': True, 'step_tag_kind': 'C',
            'step_producer_id': self.producer.id, 'step_tag_line_ids': [(0, 0, {
                'producer_id': self.producer.id, 'product_id': self.product.id,
                'quantity': 50, 'kilos': 400, 'boxes': 50})]})
        package.action_step_validate_tag()
        row.package_id = package
        picking.button_validate()
        self.assert_received(picking)
        self.assertEqual(row.package_id, package)
        self.assertEqual(package.step_tag_line_ids.quantity, 400)

    def test_used_tag_rejected_without_changes(self):
        first = self.receipt(); first.button_validate()
        package = first.fruit_tag_line_ids.package_id
        second = self.receipt(); second.fruit_tag_line_ids.tag_number = package.name
        with self.assertRaises(ValidationError):
            second.button_validate()
        self.assertEqual(second.state, 'assigned')
        self.assertFalse(second.fruit_tag_line_ids.package_id)
        self.assertEqual(sum(package.quant_ids.mapped('quantity')), 400)

    def test_weight_failure_rolls_back_created_package_and_details(self):
        picking = self.receipt()
        picking.step_fruit_gross_kg = 401
        name = picking.fruit_tag_line_ids.tag_number
        with self.assertRaises(ValidationError):
            picking.button_validate()
        self.assertFalse(self.env['stock.quant.package'].search([('name', '=', name)]))
        self.assertFalse(picking.fruit_tag_line_ids.package_id)
        self.assertEqual(picking.move_ids.quantity, 400)

    def test_duplicate_numbers_and_operation_mismatch_rejected(self):
        picking = self.receipt((160, 240))
        picking.fruit_tag_line_ids[1].tag_number = picking.fruit_tag_line_ids[0].tag_number
        with self.assertRaises(ValidationError):
            picking.button_validate()
        picking.fruit_tag_line_ids[1].tag_number += '-B'
        picking.move_ids.quantity = 399
        with self.assertRaises(ValidationError):
            picking.button_validate()
        self.assertFalse(picking.fruit_tag_line_ids.package_id)

    def test_existing_lot_is_preserved(self):
        self.product.tracking = 'lot'
        picking = self.receipt()
        lot = self.env['stock.lot'].create({'name': 'QA120-L', 'product_id': self.product.id,
                                          'company_id': self.env.company.id})
        picking.move_line_ids.lot_id = lot
        picking.button_validate()
        self.assert_received(picking)
        self.assertEqual(picking.move_line_ids.lot_id, lot)

    def test_receipt_header_lot_reaches_stock_tag_and_order(self):
        picking = self.receipt((160, 240))
        picking.fruit_lot = 'QA165-50'
        old = self.env['stock.lot'].create({
            'name': 'QA165-old', 'product_id': self.product.id, 'company_id': self.env.company.id})
        picking.fruit_tag_line_ids.product_id = self.product
        picking.fruit_tag_line_ids.stock_lot_id = old
        picking.move_line_ids.lot_id = old
        picking._prepare_process_tags()
        lot = picking.move_line_ids.lot_id
        self.assertEqual(lot.name, 'QA165-50')
        picking._prepare_process_tags()
        picking.button_validate()
        self.assert_received(picking)
        self.assertEqual(picking.fruit_tag_line_ids.stock_lot_id, lot)
        self.assertEqual(picking.fruit_tag_line_ids.package_id.quant_ids.lot_id, lot)
        self.assertEqual(picking.fruit_tag_line_ids.package_id.step_tag_line_ids.lot_id, lot)
        order = self.env['step.packing.production'].create({
            'step_packing_input_tag_ids': [(6, 0, picking.fruit_tag_line_ids.package_id.ids)]})
        self.assertEqual(order.step_packing_input_tag_ids.step_tag_line_ids.lot_id, lot)
        next_receipt = self.receipt()
        next_receipt.fruit_lot = 'QA165-50'
        next_receipt.button_validate()
        self.assertEqual(next_receipt.move_line_ids.lot_id, lot)
        self.assertEqual(self.env['stock.lot'].search_count([
            ('name', '=', lot.name), ('product_id', '=', self.product.id),
            ('company_id', '=', self.env.company.id)]), 1)

    def test_header_lot_is_scoped_to_product_and_company(self):
        foreign = self.env['res.company'].create({'name': 'QA165 other company'})
        self.env['stock.lot'].create({'name': 'QA165-shared-name', 'product_id': self.product.id,
                                     'company_id': foreign.id})
        other = self.env['product.product'].create({
            'name': 'QA165 other fruit', 'is_storable': True,
            'uom_id': self.product.uom_id.id, 'uom_po_id': self.product.uom_id.id})
        first = self.receipt()
        second = self.receipt(product=other, packaging=self.env['product.packaging'].create({
            'name': 'QA165 packaging', 'product_id': other.id, 'qty': 8}))
        for picking in first | second:
            picking.fruit_lot = 'QA165-shared-name'
            picking.button_validate()
        self.assertNotEqual(first.move_line_ids.lot_id, second.move_line_ids.lot_id)
        self.assertEqual((first | second).move_line_ids.lot_id.company_id, self.env.company)

    def test_native_backorder_keeps_remaining_demand_without_old_tags(self):
        picking = self.receipt((160,), demand=400)
        action = picking.button_validate()
        self.assertEqual(action['res_model'], 'stock.backorder.confirmation')
        wizard = self.env[action['res_model']].with_context(action['context']).create({})
        wizard.process()
        self.assert_received(picking)
        backorder = self.env['stock.picking'].search([('backorder_id', '=', picking.id)])
        self.assertEqual(backorder.move_ids.product_uom_qty, 240)
        self.assertFalse(backorder.fruit_tag_line_ids)
        self.assertEqual(backorder.step_fruit_gross_kg, 0)

    def test_unit_products_use_packaging_conversion(self):
        product = self.env['product.product'].create({'name': 'QA120 unidad', 'is_storable': True})
        packaging = self.env['product.packaging'].create({'name': 'QA120 caja unidad',
                                                        'product_id': product.id, 'qty': 1})
        picking = self.receipt(product=product, packaging=packaging, demand=50)
        picking.button_validate()
        self.assert_received(picking)
        self.assertEqual(picking.move_ids.quantity, 50)
        self.assertEqual(picking.fruit_tag_line_ids.package_id.step_actual_kg, 400)

    def test_form_hides_manual_package_and_container_section(self):
        view = self.env.ref('step_packing_reception_revision.view_process_reception_form')
        arch = etree.fromstring(self.env['stock.picking'].get_view(view_id=view.id, view_type='form')['arch'])
        self.assertEqual(arch.xpath("//field[@name='fruit_tag_line_ids']/list/field[@name='package_id']/@column_invisible"), ['True'])
        self.assertEqual(arch.xpath("//field[@name='step_container_transfer_ids']/@invisible"), ['1'])
        self.assertEqual(arch.xpath("//button[@name='action_prepare_fruit_stock']/@invisible"), ['1'])

    def test_excel_preserves_stock_quantity_separately_from_boxes(self):
        picking = self.receipt()
        picking.fruit_tag_line_ids.unlink()
        self.product.default_code = 'QA120-KG'
        workbook = Workbook(); sheet = workbook.active
        sheet.append(['Tarja', 'Producto', 'Cantidad', 'Kilos', 'Cajas', 'Peso bruto', 'Destare'])
        sheet.append(['QA120-XLS-%s' % picking.id, 'QA120-KG', 400, 400, 50, 410, 10])
        stream = BytesIO(); workbook.save(stream)
        wizard = self.env['step.fruit.reception.import'].create({
            'picking_id': picking.id, 'filename': 'tarjas.xlsx', 'file': base64.b64encode(stream.getvalue())})
        wizard.action_import()
        row = picking.fruit_tag_line_ids
        self.assertEqual(row.quantity, 50)
        self.assertEqual(row.step_import_stock_quantity, 400)
        self.assertEqual(row.packaging_id, self.packaging)
        picking.button_validate()
        self.assert_received(picking)
        self.assertEqual(row.package_id.step_tag_line_ids.quantity, 400)

    def test_pending_legacy_excel_row_keeps_its_original_quantity(self):
        picking = self.receipt()
        row = picking.fruit_tag_line_ids
        package = self.env['stock.quant.package'].create({
            'name': row.tag_number, 'is_fruit_tag': True, 'step_tag_kind': 'C',
            'step_producer_id': self.producer.id, 'box_count': 50})
        row.write({'package_id': package.id, 'quantity': 400, 'box_count': 50,
                   'uom_id': self.product.uom_id.id, 'packaging_id': False})
        picking.button_validate()
        self.assert_received(picking)
        self.assertEqual(row.quantity, 50)
        self.assertEqual(row.step_import_stock_quantity, 400)
        self.assertEqual(row.package_id, package)

    def test_imported_stock_mismatch_is_rejected_atomically(self):
        picking = self.receipt()
        row = picking.fruit_tag_line_ids
        row.step_import_stock_quantity = 399
        with self.assertRaises(ValidationError):
            picking.button_validate()
        self.assertFalse(row.package_id)
        self.assertEqual(picking.move_ids.quantity, 400)

    def test_real_kilo_correction_preserves_600_physical_containers(self):
        from odoo.tests import Form
        self.packaging.qty=2
        picking=self.receipt((408,400,392.5),demand=1200.5)
        for row in picking.fruit_tag_line_ids:row.quantity=200
        move=picking.move_ids
        self.assertEqual(move.step_fruit_packaging_qty,600)
        move.step_fruit_packaging_qty=600
        self.assertEqual(move.quantity,1200)
        with Form(picking,view='step_packing_reception_revision.view_process_reception_form') as form:
            with form.move_ids_without_package.edit(0) as line:line.quantity=1200.5
        self.env.flush_all();move.invalidate_recordset()
        self.assertEqual(move.quantity,1200.5)
        self.assertEqual(move.step_fruit_packaging_qty,600)
        self.assertEqual(move.product_uom_qty,1200.5)
        picking.button_validate()
        self.assertEqual(picking.state,'done')
        self.assertEqual(move.step_fruit_packaging_qty,600)
        self.assertEqual(sum(picking.fruit_tag_line_ids.package_id.mapped('box_count')),600)
        self.assertAlmostEqual(sum(picking.fruit_tag_line_ids.package_id.quant_ids.mapped('quantity')),1200.5)

    def test_tag_entry_preserves_manual_operations_summary(self):
        from odoo.tests import Form

        picking = self.receipt((163, 239), demand=402)
        picking.fruit_tag_line_ids.unlink()
        move = picking.move_ids
        pallet = self.env['stock.package.type'].create({'name': 'QA153 pallet'})
        view = 'step_packing_reception_revision.view_process_reception_form'
        with Form(picking, view=view) as form:
            with form.move_ids_without_package.edit(0) as operation:
                operation.step_fruit_pallet_type_id = pallet
                operation.step_fruit_pallet_qty = 2
                operation.step_fruit_packaging_qty = 50
        with Form(picking, view=view) as form:
            with form.move_ids_without_package.edit(0) as operation:
                operation.quantity = 402
        for index, (boxes, kilos) in enumerate(((20, 163), (30, 239))):
            with Form(picking, view=view) as form:
                with form.fruit_tag_line_ids.new() as tag:
                    tag.tag_number = 'QA153-%s-%s' % (picking.id, index)
                    tag.product_id = self.product
                    tag.packaging_id = self.packaging
                    tag.quantity = boxes
                    tag.kilos = kilos
            self.assertEqual(move.product_packaging_id, self.packaging)
            self.assertEqual(move.step_fruit_packaging_qty, 50)
            self.assertEqual(move.step_fruit_pallet_type_id, pallet)
            self.assertEqual(move.step_fruit_pallet_qty, 2)
            self.assertEqual(move.product_uom_qty, 402)
            self.assertEqual(move.quantity, 402)
        picking.button_validate()
        self.assert_received(picking)

    def test_net_weight_ratio_and_safe_empty_count(self):
        row=self.env['step.packing.picking.tag.line'].new({'quantity':200,'kilos':408})
        self.assertAlmostEqual(row.step_kg_per_box,2.04)
        row.quantity=0
        self.assertEqual(row.step_kg_per_box,0)

    def test_reclassify_received_c_tags_without_rewriting_the_receipt(self):
        from odoo import Command
        from odoo.exceptions import AccessError, UserError
        from odoo.tests.common import new_test_user

        self.product.tracking = 'lot'
        picking = self.receipt((160, 240, 80), demand=480)
        picking.fruit_lot = 'QA196'
        picking.button_validate()
        self.assert_received(picking)
        target = self.env['product.product'].create({
            'name': 'QA196 corrected fruit', 'is_storable': True, 'tracking': 'lot',
            'uom_id': self.product.uom_id.id, 'uom_po_id': self.product.uom_id.id,
        })
        adjustment = self.env['stock.location'].create({
            'name': 'QA196 inventory adjustment', 'usage': 'inventory', 'company_id': picking.company_id.id,
        })
        (target | self.product).with_company(picking.company_id).property_stock_inventory = adjustment
        manager = new_test_user(self.env(context={**self.env.context, 'no_reset_password': True}),
            login='qa196-stock-manager', groups='stock.group_stock_manager',
            company_id=picking.company_id.id, company_ids=[Command.set(picking.company_id.ids)])
        operator = new_test_user(self.env(context={**self.env.context, 'no_reset_password': True}),
            login='qa196-stock-user', groups='stock.group_stock_user',
            company_id=picking.company_id.id, company_ids=[Command.set(picking.company_id.ids)])
        with self.assertRaises(AccessError):
            picking.with_user(operator).action_step_correct_c_product()
        rows = picking.fruit_tag_line_ids
        tags = rows.package_id
        old_lot = rows.stock_lot_id
        original = picking.move_line_ids.read(['product_id', 'quantity', 'lot_id', 'owner_id', 'result_package_id'])
        original_moves = picking.move_ids.read(['product_id', 'quantity', 'step_fruit_packaging_qty'])
        with self.assertRaises(UserError):
            rows[:1].write({'product_id': target.id})
        action = picking.with_user(manager).action_step_correct_c_product()
        wizard = self.env[action['res_model']].with_user(manager).with_context(action['context']).create({
            'line_ids': [Command.set(rows[:2].ids)], 'product_id': target.id, 'reason': 'QA196 reclasificación',
        })
        wizard.action_apply()
        self.assertEqual(picking.state, 'done')
        self.assertEqual(picking.move_line_ids.read(['product_id', 'quantity', 'lot_id', 'owner_id', 'result_package_id']), original)
        self.assertEqual(picking.move_ids.read(['product_id', 'quantity', 'step_fruit_packaging_qty']), original_moves)
        self.assertEqual(rows.package_id, tags)
        self.assertEqual(rows[:2].product_id, target)
        self.assertEqual(rows[2].product_id, self.product)
        self.assertEqual(rows[2].stock_lot_id, old_lot)
        self.assertEqual(rows[:2].stock_lot_id.name, old_lot.name)
        for row in rows[:2]:
            current = row.package_id.quant_ids.filtered(lambda quant: quant.quantity)
            self.assertEqual((current.product_id, current.owner_id, current.lot_id),
                             (target, self.producer, row.stock_lot_id))
            self.assertEqual(current.quantity, row.kilos)
            self.assertEqual(row.package_id.step_tag_line_ids.product_id, target)
        moves = self.env['stock.move'].search([('step_receipt_correction_id', '=', picking.id)])
        self.assertEqual(len(moves), 4)
        self.assertFalse(moves.stock_valuation_layer_ids)
        self.assertEqual(set(moves.mapped('step_receipt_correction_direction')), {'remove', 'add'})
        with self.assertRaises(ValidationError):
            wizard.action_apply()


    def test_product_correction_after_received_producer_change(self):
        from odoo import Command
        from odoo.exceptions import UserError

        if 'step.receipt.producer.change' not in self.env:
            self.skipTest('Producer correction is not installed')
        self.product.tracking = 'lot'
        picking = self.receipt((160, 240))
        picking.fruit_lot = 'QA392'
        picking.button_validate()
        rows = picking.fruit_tag_line_ids
        target = self.env['product.product'].create({
            'name': 'QA392 corrected fruit', 'is_storable': True, 'tracking': 'lot',
            'uom_id': self.product.uom_id.id, 'uom_po_id': self.product.uom_id.id,
        })
        adjustment = self.env['stock.location'].create({
            'name': 'QA392 inventory adjustment', 'usage': 'inventory', 'company_id': picking.company_id.id,
        })
        (target | self.product).with_company(picking.company_id).property_stock_inventory = adjustment
        producer = self.env['res.partner'].create({'name': 'QA392 corrected producer', 'is_productor': True})
        action = picking.action_step_change_received_producer()
        self.env[action['res_model']].with_context(action['context']).create({
            'producer_id': producer.id, 'reason': 'QA392 ownership correction',
        }).action_apply()
        history_fields = ['product_id', 'quantity', 'lot_id', 'owner_id', 'package_id', 'result_package_id']
        original = picking.move_line_ids.read(history_fields)
        producer_moves = picking.step_producer_change_move_ids
        producer_history = producer_moves.move_line_ids.read(history_fields)
        self.assertEqual(len(producer_moves), 4)

        action = picking.action_step_correct_c_product()
        wizard = self.env[action['res_model']].with_context(action['context']).create({
            'line_ids': [Command.set(rows[:1].ids)], 'product_id': target.id, 'reason': 'QA392 correction',
        })
        wizard.action_apply()
        row = rows[:1]
        quant = row.package_id.quant_ids.filtered(lambda q: q.quantity)
        self.assertEqual((quant.product_id, quant.owner_id, quant.quantity, quant.lot_id),
                         (target, producer, row.kilos, row.stock_lot_id))
        self.assertEqual(row.stock_lot_id.name, 'QA392')
        self.assertEqual(row.package_id.step_tag_line_ids.producer_id, producer)
        self.assertEqual(rows[1].product_id, self.product)
        self.assertEqual(rows[1].package_id.owner_id, producer)
        self.assertEqual(picking.move_line_ids.read(history_fields), original)
        self.assertEqual(producer_moves.move_line_ids.read(history_fields), producer_history)
        self.assertEqual(len(row.step_product_correction_move_ids), 2)
        self.assertFalse(row.step_product_correction_move_ids.stock_valuation_layer_ids)

        # A real unrelated inventory move remains ineligible even if the
        # package returns to its original location with all quantities intact.
        tag = rows[1].package_id
        quant = tag.quant_ids.filtered(lambda q: q.quantity)
        location = quant.location_id
        temporary = self.env['stock.location'].create({
            'name': 'QA392 internal transfer', 'usage': 'internal', 'company_id': picking.company_id.id,
            'location_id': self.wh.view_location_id.id,
        })
        for source, destination in ((location, temporary), (temporary, location)):
            move = self.env['stock.move'].create({
                'name': 'QA392 unrelated transfer', 'product_id': self.product.id,
                'product_uom': self.product.uom_id.id, 'product_uom_qty': rows[1].kilos,
                'location_id': source.id, 'location_dest_id': destination.id,
                'state': 'confirmed', 'picked': True,
                'move_line_ids': [Command.create({
                    'product_id': self.product.id, 'product_uom_id': self.product.uom_id.id,
                    'quantity': rows[1].kilos, 'lot_id': rows[1].stock_lot_id.id,
                    'location_id': source.id, 'location_dest_id': destination.id,
                    'package_id': tag.id, 'result_package_id': tag.id,
                    'owner_id': producer.id, 'picked': True,
                })],
            })
            move._action_done()
        self.assertEqual(tag.location_id, location)
        wizard.line_ids = rows[1]
        with self.assertRaisesRegex(UserError, 'movimientos posteriores'):
            wizard.action_apply()
        self.assertEqual(rows[1].product_id, self.product)
