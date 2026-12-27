from io import BytesIO
import base64

from odoo.exceptions import UserError, ValidationError
from odoo.tests import TransactionCase, tagged
from openpyxl import Workbook

from odoo.addons.step_packing_operations.tests.test_packing_operations import TestPackingOperations
from ..models.repack_excel_reader import HEADERS


@tagged('post_install', '-at_install', 'step_packing_producer_change')
class RepackExcelCase(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.location = cls.env['stock.warehouse'].search([('company_id','=',cls.company.id)], limit=1).lot_stock_id
        cls.process = cls.env['step.packing.process.type'].create({
            'name':'T385 Repaletizado', 'step_category':'correction', 'company_id':cls.company.id})
        cls.line = cls.env['step.packing.line'].create({'name':'T385 Línea','company_id':cls.company.id})
        cls.plant = cls.env['res.partner'].create({'name':'T385 Packing'})
        cls.producer = cls.env['res.partner'].create({'name':'T385 Origen','is_productor':True})
        cls.species = cls.env['step.especie'].create({'name':'T385 Cereza','type_especie':'frutal','group_especie':'fruta_h'})
        group = cls.env['step.grupo.variedad'].create({'name':'T385 Grupo','especie_id':cls.species.id})
        cls.variety = cls.env['step.variedad'].create({'name':'T385 Variedad','cod_variedad':'T385V',
            'especie_id':cls.species.id,'grupo_variedad_id':group.id})
        category = cls.env['product.category'].create({'name':'T385 Fruta',
            'property_cost_method':'average','property_valuation':'manual_periodic'})
        cls.product = cls.env['product.product'].create({'name':'T385 Caja','default_code':'T385-C',
            'is_storable':True,'categ_id':category.id,'standard_price':10,'grupo_labor':'pack'})
        cls.bulk = cls.env['product.product'].create({'name':'T385 Bulk','default_code':'T385-B',
            'is_storable':True,'categ_id':category.id,'standard_price':20,'grupo_labor':'pack'})
        cls.packaging = cls.env['product.packaging'].create({'name':'T385 Embalaje','product_id':cls.product.id,'qty':1})

    def _source(self, name, kind, product, kilos, boxes):
        source = TestPackingOperations._tag(self, name, kind, product, kilos, boxes, 'export' if kind == 'E' else False)
        source.action_step_validate_tag()
        self.env['stock.quant']._update_available_quantity(product,self.location,boxes,package_id=source)
        return source

    def _wizard(self, rows):
        workbook = Workbook()
        sheet = workbook.active
        sheet.append(['REPALETIZADO'])
        sheet.append(list(HEADERS))
        for row in rows:
            sheet.append(row)
        binary = BytesIO()
        workbook.save(binary)
        workbook.close()
        return self.env['step.packing.repack.excel'].create({'file':base64.b64encode(binary.getvalue()),
            'filename':'T385.xlsx'})

    def _row(self, source, target, folio=2, kind='E', boxes=None, kilos=None, product=None, package=None):
        return [folio,'2026-11-25',self.process.name,self.plant.name,self.line.name,
                source.name,source.step_tag_kind,None,None,None,None,source.step_actual_boxes,None,
                target,kind,None,product,package,None,boxes,kilos]

    def test_merge_inherits_and_retry(self):
        first = self._source('T385-E43','E',self.product,475,190)
        second = self._source('T385-E33','E',self.product,485,194)
        rows = [self._row(first,'T385-PL24',boxes=384),
                [2,None,None,None,None,second.name,'E',None,None,None,None,194,None,None,'E']]
        wizard = self._wizard(rows)
        wizard.action_preview()
        self.assertIn('960',wizard.preview)
        action = wizard.action_import()
        repack = self.env['step.packing.repack'].browse(action['res_id'])
        self.assertEqual(repack.excel_folio,'2')
        self.assertEqual(repack.state,'draft')
        repack.action_validate()
        target = repack.target_tag_ids
        self.assertEqual(target.name,'T385-PL24')
        self.assertEqual(target.step_tag_state,'validated')
        self.assertEqual(target.step_actual_kg,960)
        self.assertEqual(target.step_actual_boxes,384)
        self.assertEqual(target.quant_ids.product_id,self.product)
        self.assertEqual(sum(target.quant_ids.mapped('quantity')),384)
        self.assertEqual(target.step_tag_line_ids.source_package_id,first|second)
        self.assertEqual(set((first|second).mapped('step_tag_state')),{'repalletized'})
        self.assertEqual(wizard.action_import()['res_id'],repack.id)

    def test_bulk_conversion_preserves_kilos_and_value(self):
        source = self._source('T385-BULK','C',self.bulk,100,10)
        wizard = self._wizard([self._row(source,'T385-EXPORT',folio=3,kind='E',boxes=40,kilos=100,
                                        product=self.product.default_code,package=self.packaging.name)])
        repack = self.env['step.packing.repack'].browse(wizard.action_import()['res_id'])
        repack.action_validate()
        target = repack.target_tag_ids
        self.assertEqual(target.step_tag_kind,'E')
        self.assertEqual(target.step_packaging_id,self.packaging)
        self.assertEqual(target.step_actual_kg,100)
        self.assertEqual(target.step_actual_boxes,40)
        self.assertEqual(target.step_tag_line_ids.product_id,self.product)
        self.assertEqual(target.step_tag_line_ids.source_package_id,source)
        self.assertEqual(sum(target.quant_ids.mapped('quantity')),40)
        self.assertEqual(sum(source.quant_ids.mapped('quantity')),0)
        moves = (repack.picking_id | repack.excel_conversion_picking_ids).move_ids
        self.assertEqual(set(moves.mapped('state')),{'done'})
        self.assertTrue(self.company.currency_id.is_zero(sum(moves.stock_valuation_layer_ids.mapped('value'))))

    def test_reject_kilo_difference_and_duplicate_source(self):
        source = self._source('T385-WEIGHT','E',self.product,50,10)
        wizard = self._wizard([self._row(source,'T385-BAD',kilos=49)])
        with self.assertRaises(UserError), self.cr.savepoint():
            wizard.action_import()
        self.assertFalse(self.env['step.packing.repack'].search([('excel_folio','=','2'),('company_id','=',self.company.id)]))
        self.assertEqual(source.step_tag_state,'validated')
        duplicate = self._wizard([self._row(source,'T385-ONE'),self._row(source,'T385-TWO')])
        with self.assertRaises(UserError), self.cr.savepoint():
            duplicate.action_preview()

    def _partial_row(self, source, target, source_boxes, source_kilos=None, **kwargs):
        row = self._row(source, target, **kwargs)
        row[11] = source_boxes
        row[12] = source_kilos
        return row

    def test_partial_successive_balance_and_overdraw(self):
        source = self._source('T385-PARTIAL', 'E', self.product, 250, 100)
        detail = source.step_tag_line_ids
        wizard = self._wizard([self._partial_row(source, 'T385-PARTIAL-A', 25, 62.5)])
        first = self.env['step.packing.repack'].browse(wizard.action_import()['res_id'])
        first.action_validate()
        self.assertEqual(source.name, 'T385-PARTIAL')
        self.assertEqual(source.step_tag_state, 'validated')
        self.assertEqual(source.step_actual_boxes, 75)
        self.assertEqual(source.box_count, 75)
        self.assertAlmostEqual(source.step_actual_kg, 187.5)
        self.assertEqual(detail.quantity, 75)
        self.assertEqual(detail.excel_initial_boxes, 100)
        self.assertEqual(detail.excel_initial_kilos, 250)
        self.assertEqual(sum(source.quant_ids.mapped('quantity')), 75)
        self.assertEqual(first.target_tag_ids.step_actual_boxes, 25)
        self.assertEqual(first.target_tag_ids.step_actual_kg, 62.5)
        self.assertEqual(wizard.action_import()['res_id'], first.id)
        for boxes, kilos in ((76, None), (10, 30)):
            bad = self._wizard([self._partial_row(source, 'T385-PARTIAL-BAD', boxes, kilos, folio=3)])
            with self.assertRaises(UserError), self.cr.savepoint():
                bad.action_import()
        second = self._wizard([self._partial_row(source, 'T385-PARTIAL-B', 35, 87.5, folio=4)])
        self.env['step.packing.repack'].browse(second.action_import()['res_id']).action_validate()
        self.assertEqual(source.step_actual_boxes, 40)
        self.assertEqual(source.step_actual_kg, 100)
        self.assertEqual(detail.excel_initial_quantity, 100)
        final = self._wizard([self._partial_row(source, 'T385-PARTIAL-C', 40, 100, folio=5)])
        self.env['step.packing.repack'].browse(final.action_import()['res_id']).action_validate()
        self.assertEqual(source.step_tag_state, 'repalletized')
        self.assertEqual(sum(source.quant_ids.mapped('quantity')), 0)
        self.assertEqual(source.excel_original_kilos, 250)

    def test_multiple_allocations_and_stale_draft(self):
        source = self._source('T385-MANY', 'E', self.product, 100, 40)
        stale = self._wizard([self._partial_row(source, 'T385-STALE', 30, folio=6)])
        stale_repack = self.env['step.packing.repack'].browse(stale.action_import()['res_id'])
        wizard = self._wizard([
            self._partial_row(source, 'T385-MANY-A', 10, 25, folio=7),
            self._partial_row(source, 'T385-MANY-B', 10, 25, folio=7),
            self._partial_row(source, 'T385-MANY-C', 5, 12.5, folio=8),
        ])
        action = wizard.action_import()
        repacks = self.env['step.packing.repack'].search(action['domain'], order='id')
        self.assertEqual(len(repacks), 2)
        repacks.action_validate()
        self.assertEqual(source.step_tag_state, 'validated')
        self.assertEqual(source.step_actual_boxes, 15)
        self.assertEqual(source.step_actual_kg, 37.5)
        self.assertEqual(sum(repacks.target_tag_ids.mapped('step_actual_kg')), 62.5)
        self.assertEqual(sum(source.quant_ids.mapped('quantity')), 15)
        with self.assertRaises(ValidationError), self.cr.savepoint():
            stale_repack.action_validate()
        self.assertEqual(stale_repack.state, 'draft')
        self.assertEqual(source.step_actual_boxes, 15)
        excessive = self._wizard([
            self._partial_row(source, 'T385-OVER-A', 10, folio=9),
            self._partial_row(source, 'T385-OVER-B', 10, folio=10),
        ])
        with self.assertRaises(UserError), self.cr.savepoint():
            excessive.action_preview()

    def test_partial_conversion(self):
        source = self._source('T385-PARTIAL-BULK', 'C', self.bulk, 100, 10)
        wizard = self._wizard([self._partial_row(source, 'T385-PARTIAL-EXPORT', 4, 40, folio=11,
            kind='E', boxes=16, kilos=40, product=self.product.default_code, package=self.packaging.name)])
        repack = self.env['step.packing.repack'].browse(wizard.action_import()['res_id'])
        repack.action_validate()
        self.assertEqual(source.step_actual_boxes, 6)
        self.assertEqual(source.step_actual_kg, 60)
        self.assertEqual(sum(source.quant_ids.mapped('quantity')), 6)
        self.assertEqual(repack.target_tag_ids.step_actual_boxes, 16)
        self.assertEqual(repack.target_tag_ids.step_actual_kg, 40)
        moves = (repack.picking_id | repack.excel_conversion_picking_ids).move_ids
        self.assertTrue(self.company.currency_id.is_zero(sum(moves.stock_valuation_layer_ids.mapped('value'))))
    def test_partial_preserves_original_order_balance(self):
        order = self.env['step.packing.production'].create({'fruit_grower_id': self.producer.id,
            'fruit_species_id': self.species.id, 'fruit_variety_id': self.variety.id})
        source = TestPackingOperations._tag(self, 'T385-OT-E', 'E', self.product, 40, 16, 'export')
        source.step_packing_production_id = order
        source.action_step_validate_tag()
        self.env['stock.quant']._update_available_quantity(self.product, self.location, 16, package_id=source,
            lot_id=source.step_tag_line_ids.lot_id)
        self.assertEqual(order.step_packing_export_kg, 40)
        second = self._wizard([self._partial_row(source, 'T385-OT-REPACK', 4, 10, folio=12)])
        self.env['step.packing.repack'].browse(second.action_import()['res_id']).action_validate()
        self.assertEqual(source.step_actual_kg, 30)
        self.assertEqual(order.step_packing_export_kg, 40)
        self.assertEqual(source.excel_original_boxes, 16)
        self.assertEqual(source.excel_original_kilos, 40)

    def test_effective_menu_and_form(self):
        menu = self.env.ref('step_packing_producer_change.menu_repack_excel')
        self.assertEqual(menu.action.res_model,'step.packing.repack.excel')
        view = self.env['step.packing.repack.excel'].get_view(view_type='form')['arch']
        self.assertIn('name="action_preview"',view)
        self.assertIn('name="action_import"',view)
        form = self.env['step.packing.repack'].get_view(view_type='form')['arch']
        self.assertIn('name="excel_folio"',form)
        self.assertIn('name="excel_target_product_id"',form)
