import base64
from io import BytesIO

from openpyxl import Workbook

from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class PackedExcelCase(TransactionCase):
    def test_sample_layout_creates_drafts_and_receives_export_tags(self):
        company = self.env.company
        company.step_fruit_inventory_enabled = True
        warehouse = self.env['stock.warehouse'].search([('company_id', '=', company.id)], limit=1)
        producer = self.env['res.partner'].create({'name': 'T255 Productor', 'is_productor': True})
        packing = self.env['res.partner'].create({'name': 'T255 Packing', 'step_export_packing': True})
        farm = self.env['step.fundo'].create({'name': 'T255 Fundo', 'partner_id': producer.id})
        species = self.env['step.especie'].create({
            'name': 'T255 especie', 'type_especie': 'frutal', 'group_especie': 'fruta_h',
        })
        group = self.env['step.grupo.variedad'].create({'name': 'T255 grupo', 'especie_id': species.id})
        variety = self.env['step.variedad'].create({
            'name': 'T255 variedad', 'cod_variedad': 'T255', 'especie_id': species.id, 'grupo_variedad_id': group.id,
        })
        kg = self.env.ref('uom.product_uom_kgm')
        product = self.env['product.product'].create({
            'name': 'T255 fruta', 'is_storable': True, 'uom_id': kg.id, 'uom_po_id': kg.id, 'tracking': 'lot',
        })
        packaging = self.env['product.packaging'].create({
            'name': 'T255 envase', 'product_id': product.id, 'qty': 3, 'step_packaging_group': 'export',
        })
        category = self.env['step.management.fruit.category'].create({'name': 'T255 categoría', 'code': 'T255'})
        fruit_class = self.env['step.management.fruit.class'].create({
            'name': 'Exportación T255', 'code': 'T255', 'category_id': category.id,
        })
        season = self.env['step.temporada'].create({'name': 'T255 temporada', 'code': 'T255'})
        workbook = Workbook()
        sheet = workbook.active
        sheet.cell(8, 1, 'HISTORIAL DE RECEPCIONES DE FRUTA')
        for column, label in enumerate(('Folio Recep', 'N° Guía', 'N° Lote', 'Fecha/Hora Recep', 'Especie',
            'Variedad', 'Cliente', 'Productor', 'Envase', 'N° Cajas', 'KG Netos', 'Tipo Recep',
            'Concepto Fruta', 'Fruta Gasificada', 'Fruta Con Frio', 'Fruta Palletizada', 'Clasificación'), 1):
            sheet.cell(10, column, label)
        for index in range(1, 3):
            sheet.append(['T255-recep', 'T255-guia', f'T255-E-{index}', '29-11-2026 07:40',
                species.name, variety.name, 'Cliente', farm.name, packaging.name,
                6 * index, 18.25 * index, 'RECEPCION FRUTA EMBALADA', 'CONVENCIONAL',
                'N', 'S', 'S', None])
        sheet.append([None] * 8 + ['>>Totales', '=SUM(J11:J12)', '=SUM(K11:K12)'])
        binary = BytesIO()
        workbook.save(binary)
        wizard = self.env['step.external.fruit.reception.import'].with_context(default_reception_kind='packed').create({
            'picking_type_id': warehouse.in_type_id.id, 'packing_id': packing.id, 'season_id': season.id,
            'product_id': product.id, 'category_id': category.id, 'fruit_class_id': fruit_class.id,
            'file': base64.b64encode(binary.getvalue()), 'filename': 't255.xlsx',
        })
        self.assertEqual(wizard.action_review()['id'],
                         self.env.ref('step_packing_ticket_revision.action_external_packed_reception_import').id)
        self.assertEqual(wizard.reviewed_row, 10)
        self.assertIn('1 borradores', wizard.review_note)
        action = wizard.action_import()
        receipt = self.env['stock.picking'].search(action['domain'])
        self.assertEqual(receipt.state, 'draft')
        self.assertEqual(receipt.step_fruit_reception_kind, 'packed')
        self.assertEqual(receipt.step_fruit_origin_class_id, fruit_class)
        self.assertEqual(receipt.step_reception_container_qty, 18)
        self.assertEqual(receipt.step_reception_net_kg, 54.75)
        self.assertFalse(receipt.move_ids or receipt.fruit_tag_line_ids.package_id)
        with self.assertRaises(UserError), self.cr.savepoint():
            wizard.action_import()
        receipt.button_validate()
        self.assertEqual(receipt.state, 'done')
        tags = receipt.fruit_tag_line_ids.package_id
        self.assertEqual(len(tags), 2)
        self.assertEqual(set(tags.mapped('step_tag_kind')), {'E'})
        self.assertEqual(set(tags.mapped('step_tag_state')), {'validated'})
        self.assertEqual(set(tags.mapped('step_packing_result')), {'export'})
        self.assertEqual(tags.step_packaging_id, packaging)
        self.assertEqual(tags.fruit_class_id, fruit_class)
        self.assertEqual(tags.step_producer_id, producer)
        self.assertEqual(sum(tags.quant_ids.mapped('quantity')), 54.75)
        self.assertFalse(tags.quant_ids.owner_id)
        self.assertEqual(set(tags.quant_ids.lot_id.mapped('name')), {'T255-E-1', 'T255-E-2'})
