import base64
from datetime import date, datetime
from io import BytesIO

from openpyxl import Workbook

from odoo import Command
from odoo.exceptions import UserError, ValidationError
from odoo.tests import TransactionCase, tagged

from ..external_multitag import IMPORT


@tagged('post_install', '-at_install')
class ExternalReceiptCase(TransactionCase):
    def test_process_review_identifies_unrecognized_packed_header_and_excel_rows(self):
        book = Workbook()
        sheet = book.active
        sheet.append(['FRUTA PROCESADA'])
        sheet.append(['Nº OP', 'Nº GUÍA', 'Nº LOTE', 'LINEA OP', 'PRODUCTOR', 'ESPECIE', 'VARIEDAD',
                      'CONCEPTO FRUTA', 'KILOS', 'CANT BANDEJAS'])
        for row, tag in ((3, 'C-1'), (4, 'C-2'), (6, 'C-3')):
            for column, value in enumerate([22, 264, tag, 2, 'Productor', 'Arándano', 'Duke',
                                            'Convencional', 100, 20], 1):
                sheet.cell(row, column, value)
        sheet.append(['FRUTA EMBALADA'])
        sheet.append(['Nº OP', 'FOLIO PALLET', 'F.EMBALAJE', 'LINEA', 'PRODUCTOR', 'ESPECIE', 'VARIEDAD',
                      'CONCEPTO FRUTA', 'EMBALAJE', 'TIPO', 'CANT CAJAS', 'KG NETOS', 'KG BRUTOS',
                      'CALIBRE', 'REFERENCIA'])
        sheet.append([22, 'E-1', '2026-11-20', 2, 'Productor', 'Arándano', 'Duke',
                      'Convencional', 'Caja', 'Pallet', 20, 80, 85, '16+', None])
        data = BytesIO()
        book.save(data)
        wizard = self.env['step.external.packing.process.import'].new({
            'file': base64.b64encode(data.getvalue()), 'filename': 'proceso.xlsx',
        })
        with self.assertRaises(UserError) as caught:
            wizard.action_review()
        error = str(caught.exception)
        self.assertIn('OP 22, línea 2, filas 3–4, 6 del Excel', error)
        self.assertIn('Fila 8 del Excel, encabezado de Fruta embalada', error)
        self.assertIn('KG Embalado, KG de Exportación', error)
        self.assertFalse(wizard.reviewed)

        sheet['L8'], sheet['M8'], sheet['D9'] = 'KG Embalado', 'KG de Exportación', 3
        data = BytesIO()
        book.save(data)
        wizard = self.env['step.external.packing.process.import'].new({
            'file': base64.b64encode(data.getvalue()), 'filename': 'proceso.xlsx',
        })
        with self.assertRaises(UserError) as caught:
            wizard.action_review()
        error = str(caught.exception)
        self.assertIn('OP 22, línea 2, filas 3–4, 6 del Excel. Faltan registros de Fruta embalada.', error)
        self.assertIn('OP 22, línea 3, filas 9 del Excel. Faltan registros de Fruta procesada.', error)
        self.assertFalse(wizard.reviewed)

        sheet['D9'] = 2
        for value in ('20-11-2026', '20/11/2026', '2026-11-20', datetime(2026, 11, 20)):
            with self.subTest(packing_date=value):
                sheet['C9'] = value
                data = BytesIO()
                book.save(data)
                wizard = self.env['step.external.packing.process.import'].new({
                    'file': base64.b64encode(data.getvalue()), 'filename': 'proceso.xlsx',
                })
                groups, _ = wizard._read_process()
                self.assertEqual(groups['22', '2']['fruta embalada'][0]['date'], date(2026, 11, 20))

        sheet['C9'] = '31-11-2026'
        data = BytesIO()
        book.save(data)
        wizard = self.env['step.external.packing.process.import'].new({
            'file': base64.b64encode(data.getvalue()), 'filename': 'proceso.xlsx',
        })
        with self.assertRaisesRegex(UserError, r'Fila 9 de Fruta embalada.*F\. Embalaje'):
            wizard.action_review()

    def test_review_identifies_receipt_header_column_and_excel_rows(self):
        wizard = self.env['step.external.fruit.reception.import']
        first = {'guide': '1058', 'scheduled': '2026-11-11 05:53:00', 'especie': 1,
                 'fundo': 10, 'fruit_type': 'conventional', 'classification': 'psj',
                 'number': 13, 'gassed': 'yes'}
        same_origin = dict(first, number=14, gassed='no')
        wizard._check_receipt_header('63', [first, same_origin])
        with self.assertRaises(UserError) as caught:
            wizard._check_receipt_header('63', [first, dict(same_origin, guide='1059')])
        for detail in ('63', '13', '14', 'guía'):
            self.assertIn(detail, str(caught.exception).lower())

    def test_process_list_totals_from_tags_and_existing_operations(self):
        wh = self.env['stock.warehouse'].search([('company_id', '=', self.env.company.id)], limit=1)
        picking_model = self.env['stock.picking']
        defaults = {
            'picking_type_id': wh.in_type_id.id, 'location_id': wh.in_type_id.default_location_src_id.id,
            'location_dest_id': wh.lot_stock_id.id, 'step_fruit_reception_kind': 'process',
        }
        with_tags, with_operations, empty = picking_model.create([defaults.copy() for _ in range(3)])
        kg = self.env.ref('uom.product_uom_kgm')
        products = self.env['product.product'].create([
            {'name': name, 'is_storable': True, 'uom_id': kg.id, 'uom_po_id': kg.id}
            for name in ('QA197 arándano', 'QA197 frambuesa')])
        packagings = self.env['product.packaging'].create([
            {'name': name, 'product_id': product.id, 'qty': 10}
            for name, product in zip(('QA197 caja', 'QA197 bandeja'), products)])
        move_values = {
            'name': 'QA197 operación', 'product_id': products[0].id, 'product_uom': kg.id,
            'product_packaging_id': packagings[0].id, 'product_uom_qty': 70,
            'location_id': wh.in_type_id.default_location_src_id.id, 'location_dest_id': wh.lot_stock_id.id,
            'step_fruit_manual_container_qty': 7,
        }
        self.env['stock.move'].create([
            dict(move_values, picking_id=picking.id) for picking in (with_tags, with_operations)])
        self.env['step.packing.picking.tag.line'].create([
            {'picking_id': with_tags.id, 'tag_number': 'QA197-%s' % i, 'product_id': product.id,
             'packaging_id': packaging.id, 'quantity': containers, 'kilos': kilos}
            for i, (product, packaging, containers, kilos) in enumerate(
                zip(products, packagings, (2, 3), (40.0, 42.5)), start=1)])
        columns = [
            'step_reception_product_ids', 'step_reception_packaging_ids', 'step_reception_container_qty',
            'step_reception_net_kg', 'step_reception_avg_kg',
        ]
        rows = {row['id']: row for row in (with_tags | with_operations | empty).read(columns)}
        for picking, expected in (
            (with_tags, (products.ids, packagings.ids, 5, 82.5, 16.5)),
            (with_operations, (products[:1].ids, packagings[:1].ids, 7, 70, 10)),
            (empty, ([], [], 0, 0, 0)),
        ):
            self.assertEqual(tuple(rows[picking.id][field] for field in columns), expected)

    def test_external_file_creates_native_draft_and_stock_only_on_validation(self):
        company = self.env.company
        company.step_fruit_inventory_enabled = True
        wh = self.env['stock.warehouse'].search([('company_id', '=', company.id)], limit=1)
        producer = self.env['res.partner'].create({'name': 'QA T189 Productor', 'is_productor': True})
        packing = self.env['res.partner'].create({'name': 'QA T189 Packing', 'step_export_packing': True})
        fundo = self.env['step.fundo'].create({'name': 'QA T189 Fundo', 'partner_id': producer.id})
        species = self.env['step.especie'].create({
            'name': 'QA T189 Especie', 'type_especie': 'frutal', 'group_especie': 'fruta_h',
        })
        group = self.env['step.grupo.variedad'].create({'name': 'QA T189 grupo', 'especie_id': species.id})
        varieties = self.env['step.variedad'].create([
            {'name': f'QA T189 {name}', 'cod_variedad': f'T189-{name}',
             'especie_id': species.id, 'grupo_variedad_id': group.id}
            for name in ('Azul', 'Verde')
        ])
        kg = self.env.ref('uom.product_uom_kgm')
        product = self.env['product.product'].create({'name': 'QA T189 Fruta',
            'is_storable': True, 'uom_id': kg.id, 'uom_po_id': kg.id, 'tracking': 'lot'})
        packaging = self.env['product.packaging'].create({'name': 'QA T189 Rejilla', 'product_id': product.id, 'qty': 3})
        category = self.env['step.management.fruit.category'].create({'name': 'QA T189 Categoría', 'code': 'T189'})
        fruit_class = self.env['step.management.fruit.class'].create({'name': 'QA T189 Clase', 'code': 'T189', 'category_id': category.id})
        season = self.env['step.temporada'].create({'name': 'QA T189 Temporada', 'code': 'T189'})

        workbook = Workbook()
        sheet = workbook.active
        sheet.append(['Encabezado anterior a la tabla'])
        sheet.append(['Folio Recep', 'N° Guía', 'N° Lote', 'Fecha/Hora Recep', 'Especie',
            'Variedad', 'Cliente', 'Productor', 'Envase', 'N° Cajas', 'KG Netos',
            'Tipo Recep', 'Concepto Fruta', 'Fruta Gasificada', 'Fruta Con Frio', 'Fruta Palletizada', 'Clasificación'])
        for index, variety in enumerate(varieties, 1):
            sheet.append(['QA189-01', 'QA189-GUIA', f'QA189-TARJA-{index}', '05-11-2026  02:43',
                species.name, variety.name, 'Cliente', 'Alias externo productor', 'Alias externo envase',
                10 * index, 20.5 * index, 'GRANEL PROCESO', 'CONVENCIONAL', 'S' if index == 1 else 'N', 'S', 'S' if index == 1 else 'N', 'PSJ'])
        sheet.append(['QA189-01', 'QA189-GUIA', 'QA189-RECHAZADA', '05/11/2026 02:43',
                      species.name, varieties[0].name, 'Cliente', 'Alias externo productor',
                      'Alias externo envase', 5, 10, 'RECHAZADO', 'CONVENCIONAL', 'N', 'S', 'N', 'PSJ'])
        sheet.append([None] * 8 + ['>>Totales', 35, 71.5])
        workbook.create_sheet('descripción')
        def attachment():
            binary = BytesIO()
            workbook.save(binary)
            return base64.b64encode(binary.getvalue())

        model = self.env['step.external.fruit.reception.import']
        defaults = {
            'picking_type_id': wh.in_type_id.id, 'packing_id': packing.id, 'season_id': season.id,
            'product_id': product.id, 'category_id': category.id, 'fruit_class_id': fruit_class.id,
            'filename': 'qa189.xlsx',
        }
        sheet.cell(2, 11, 'Peso del packing')
        wizard = model.create(dict(defaults, file=attachment(), template_name='QA T193 externo'))
        wizard.action_review()
        manual = wizard.column_ids.filtered(lambda line: line.source == 'Peso del packing')
        self.assertFalse(manual.target)
        manual.target = 'kilos'
        wizard.action_review()
        self.assertIn('QA189-RECHAZADA', wizard.review_note)
        wizard.alias_ids.filtered(lambda line: line.kind == 'producer').fundo_id = fundo
        wizard.alias_ids.filtered(lambda line: line.kind == 'packaging').packaging_id = packaging
        action = wizard.action_import()
        receipt = self.env['stock.picking'].browse(action['res_id'])
        self.assertEqual(receipt.state, 'draft')
        self.assertFalse(receipt.date_done)
        self.assertEqual(receipt.step_external_reception_folio, 'QA189-01')
        self.assertEqual(str(receipt.scheduled_date), '2026-11-05 05:43:00')
        self.assertEqual(receipt.fruit_fundo_id, fundo)
        self.assertFalse(receipt.step_fruit_palletized)
        self.assertFalse(receipt.step_fruit_gassed)
        self.assertEqual(receipt.step_fruit_chilled, 'yes')
        lines = receipt.fruit_tag_line_ids
        self.assertEqual(lines.variety_id, varieties)
        self.assertEqual(lines.mapped('step_fruit_palletized'), ['yes', 'no'])
        self.assertEqual(lines.mapped('step_fruit_gassed'), ['yes', 'no'])
        self.assertEqual(sum(lines.mapped('quantity')), 30)
        self.assertEqual(sum(lines.mapped('kilos')), 61.5)
        self.assertFalse(lines.package_id)
        self.assertFalse(self.env['stock.quant'].search_count([('product_id', '=', product.id)]))
        with self.assertRaises(UserError), self.cr.savepoint():
            wizard.action_import()
        receipt.button_validate()
        self.assertEqual(receipt.state, 'done')
        self.assertEqual(sum(lines.package_id.quant_ids.mapped('quantity')), 61.5)
        self.assertEqual(lines.package_id.quant_ids.owner_id, producer)
        self.assertEqual(set(lines.package_id.quant_ids.lot_id.mapped('name')), {'QA189-TARJA-1', 'QA189-TARJA-2'})

        template = self.env['step.external.fruit.reception.template'].search([('name', '=', 'QA T193 externo')])
        self.assertEqual(template.columns['peso del packing'], 'kilos')
        self.assertEqual(template.alias_ids.fundo_id, fundo)
        self.assertEqual(template.alias_ids.packaging_id, packaging)
        sheet.cell(2, 1, 'Referencia')
        sheet.cell(2, 2, 'Número de guía')
        sheet.cell(2, 8, 'Recibir de')
        sheet.cell(2, 9, 'Embalaje')
        for index in range(1, 3):
            sheet.cell(index + 2, 1, 'QA193-02')
            sheet.cell(index + 2, 2, 'QA193-GUIA')
            sheet.cell(index + 2, 3, f'QA193-TARJA-{index}')
        second = model.create(dict(defaults, file=attachment(), template_id=template.id))
        second.action_review()
        self.assertEqual(second.column_ids.filtered(lambda line: line.source == 'Referencia').target, 'folio')
        self.assertEqual(second.column_ids.filtered(lambda line: line.source == 'Peso del packing').target, 'kilos')
        self.assertEqual(second.alias_ids.fundo_id, fundo)
        self.assertEqual(second.alias_ids.packaging_id, packaging)
        another = self.env['stock.picking'].browse(second.action_import()['res_id'])
        self.assertEqual(another.step_external_reception_folio, 'QA193-02')
        self.assertEqual(another.fruit_guide_number, 'QA193-GUIA')
        self.assertEqual(another.fruit_tag_line_ids.packaging_id, packaging)
        self.assertEqual(another.state, 'draft')
        cancelled = another
        cancelled.action_cancel()
        another = self.env['stock.picking'].browse(second.action_import()['res_id'])
        self.assertNotEqual(another, cancelled)
        self.assertEqual(another.step_external_reception_folio, cancelled.step_external_reception_folio)
        another.button_validate()
        old_tags = another.fruit_tag_line_ids.package_id
        action = self.env['step.fruit.receipt.reversal'].create({
            'picking_id': another.id, 'reason': 'QA T206 ajuste de recepción',
        }).action_apply()
        corrected = self.env['stock.picking'].browse(action['res_id'])
        self.assertEqual(another.state, 'done')
        self.assertEqual(another.step_fruit_reversal_id.return_id, another)
        self.assertEqual(another.step_fruit_reversal_id.state, 'done')
        self.assertEqual(another.step_fruit_reversal_id.move_ids.origin_returned_move_id, another.move_ids)
        self.assertEqual(corrected.step_fruit_correction_of_id, another)
        self.assertEqual(corrected.step_external_reception_folio, another.step_external_reception_folio)
        self.assertEqual(corrected.state, 'draft')
        self.assertEqual(set(old_tags.mapped('step_tag_state')), {'void'})
        self.assertFalse(old_tags.quant_ids.filtered('quantity'))
        corrected.button_validate()
        self.assertEqual(corrected.state, 'done')
        fresh_tags = corrected.fruit_tag_line_ids.package_id
        self.assertFalse(old_tags & fresh_tags)
        self.assertEqual(set(old_tags.mapped('name')), set(fresh_tags.mapped('name')))
        self.assertEqual(fresh_tags.quant_ids.owner_id, producer)
        self.assertAlmostEqual(sum(fresh_tags.quant_ids.mapped('quantity')), 61.5)
        with self.assertRaises(UserError):
            another.action_step_reverse_fruit_receipt()

        other_farm = self.env['step.fundo'].create({'name': 'QA T205 Otro fundo', 'partner_id': producer.id})
        for index in range(1, 3):
            sheet.cell(index + 2, 1, 'QA205-OTRO')
            sheet.cell(index + 2, 3, f'QA205-TARJA-{index}')
        separate = model.create(dict(defaults, file=attachment(), template_id=template.id))
        separate.action_review()
        separate.alias_ids.filtered(lambda line: line.kind == 'producer').fundo_id = other_farm
        independent = self.env['stock.picking'].browse(separate.action_import()['res_id'])
        self.assertEqual(independent.fruit_guide_number, corrected.fruit_guide_number)
        self.assertEqual(independent.partner_id, corrected.partner_id)
        self.assertEqual(independent.fruit_fundo_id, other_farm)
        other_grower = self.env['res.partner'].create({'name': 'QA T268 Otro productor', 'is_productor': True})
        other_grower_farm = self.env['step.fundo'].create({
            'name': 'QA T268 Fundo del segundo productor', 'partner_id': other_grower.id,
        })
        sheet.cell(4, 6, varieties[0].name)
        for index, origin in enumerate((fundo, other_grower_farm), start=1):
            sheet.cell(index + 2, 1, 'QA214-MULTI')
            sheet.cell(index + 2, 2, 'QA214-GUIA')
            sheet.cell(index + 2, 3, f'QA214-TARJA-{index}')
            sheet.cell(index + 2, 8, origin.name)
        mixed = model.create(dict(defaults, file=attachment(), template_id=template.id, save_template=False))
        mixed.action_review()
        self.assertIn('2 borradores', mixed.review_note)
        result = mixed.action_import()
        receipts = self.env['stock.picking'].search(result['domain'])
        self.assertEqual(len(receipts), 2)
        self.assertEqual(set(receipts.mapped('step_external_reception_folio')), {'QA214-MULTI'})
        self.assertEqual(set(receipts.fruit_fundo_id.ids), {fundo.id, other_grower_farm.id})
        self.assertEqual(set(receipts.mapped('state')), {'draft'})
        self.assertEqual(sum(receipts.fruit_tag_line_ids.mapped('kilos')), 61.5)
        for receipt in receipts:
            self.assertEqual(len(receipt.fruit_tag_line_ids), 1)
            self.assertEqual(receipt.partner_id, receipt.fruit_fundo_id.partner_id)
        with self.assertRaises(UserError), self.cr.savepoint():
            mixed.action_import()

        # T239: two producer guides each cover two references of the same farm.
        # Creating one group must not make the next group a false duplicate.
        sheet.cell(2, 11, 'KG Netos')
        sheet.delete_rows(3, sheet.max_row)
        for index in range(8):
            sheet.append([
                'QA239-%s' % (index // 2), 'QA239-G%s' % (index // 4),
                'QA239-TAG-%s' % index, '20-11-2026 21:32', species.name,
                varieties[0].name, 'Cliente', fundo.name, packaging.name,
                10, 35, 'GRANEL PROCESO', 'CONVENCIONAL', 'N', 'N', 'N', '',
            ])
        shared = model.create(dict(defaults, file=attachment(), save_template=False))
        shared.action_review()
        self.assertIn('4 borradores', shared.review_note)
        stock_before = self.env['stock.quant'].search([]).read(['quantity', 'reserved_quantity'])
        imported = self.env['stock.picking'].search(shared.action_import()['domain'])
        self.assertEqual(len(imported), 4)
        self.assertEqual(set(imported.mapped('step_external_reception_folio')),
                         {'QA239-0', 'QA239-1', 'QA239-2', 'QA239-3'})
        self.assertEqual(set(imported.mapped('fruit_guide_number')), {'QA239-G0', 'QA239-G1'})
        self.assertEqual(imported.fruit_fundo_id, fundo)
        self.assertEqual(len(imported.fruit_tag_line_ids), 8)
        self.assertEqual(sum(imported.fruit_tag_line_ids.mapped('quantity')), 80)
        self.assertEqual(sum(imported.fruit_tag_line_ids.mapped('kilos')), 280)
        self.assertEqual(set(imported.mapped('state')), {'draft'})
        self.assertFalse(imported.fruit_tag_line_ids.package_id)
        self.assertEqual(self.env['stock.quant'].search([]).read(['quantity', 'reserved_quantity']), stock_before)
        with self.assertRaises(UserError), self.cr.savepoint():
            shared.action_import()
        # Changing the tags does not bypass the reference/farm duplicate check.
        for index in range(8):
            sheet.cell(index + 3, 3, 'QA239-NEW-TAG-%s' % index)
        repeated = model.create(dict(defaults, file=attachment(), save_template=False))
        with self.assertRaisesRegex(UserError, 'referencia'), self.cr.savepoint():
            repeated.action_import()
        self.assertEqual(self.env['stock.picking'].search_count([
            ('step_external_reception_folio', 'in', imported.mapped('step_external_reception_folio'))]), 4)

        process_type = self.env['step.packing.process.type'].create({'name': 'QA T193 Embalaje'})
        process_line = self.env['step.packing.line'].create({'name': 'QA T193 Línea'})
        group = self.env['step.management.caliber.group'].create({'name': 'QA T193 Calibres', 'code': 'T193'})
        caliber = self.env['step.management.fruit.caliber'].create({
            'name': 'QA16+', 'code': 'T193-16', 'group_id': group.id,
        })
        result = self.env['product.product'].create({'name': 'QA T193 Exportación', 'is_storable': True})
        export_packaging = self.env['product.packaging'].create({
            'name': 'QA T193 Caja exportación', 'product_id': result.id, 'qty': 1,
        })
        process_book = Workbook()
        process = process_book.active
        process.append(['FRUTA PROCESADA'])
        process.append(['Nº OP', 'Nº GUÍA', 'Nº LOTE', 'LINEA OP', 'PRODUCTOR', 'ESPECIE', 'VARIEDAD',
                        'CONCEPTO FRUTA', 'KILOS', 'CANT BANDEJAS'])
        process.append(['QA193-OP5', 'QA189-GUIA', 'QA189-TARJA-1', 1, 'Alias externo productor', species.name,
                        varieties[0].name, 'CONVENCIONAL', 20.5, 10])
        process.append(['FRUTA EMBALADA'])
        process.append(['Nº OP', 'FOLIO PALLET', 'F.EMBALAJE', 'LINEA', 'PRODUCTOR', 'ESPECIE', 'VARIEDAD',
                        'CONCEPTO FRUTA', 'EMBALAJE', 'TIPO', 'CANT CAJAS', 'KG EMBALADO', 'KG DE EXPORTACIÓN',
                        'CALIBRE', 'REFERENCIA'])
        process.append(['QA193-OP5', 'T193-PALLET', '2026-11-07', 1, 'Alias externo productor', species.name,
                        varieties[0].name, 'CONVENCIONAL', 'Caja externa', 'PALLET', 8, 18, 18.36,
                        caliber.name, 'Cliente externo'])
        stream = BytesIO()
        process_book.save(stream)
        values = {'packing_id': packing.id, 'line_id': process_line.id, 'process_type_id': process_type.id,
                  'file': base64.b64encode(stream.getvalue()), 'filename': 'process.xlsx', 'template_id': template.id}
        for distinct_product in (False, True):
            with self.subTest(distinct_product=distinct_product), self.assertRaisesRegex(
                    UserError, 'Fin de ensayo T316'), self.cr.savepoint():
                other_product = self.env['product.product'].create({
                    'name': 'QA T316 Fruta', 'is_storable': True, 'uom_id': kg.id, 'uom_po_id': kg.id,
                    'tracking': 'lot',
                }) if distinct_product else product
                alternate = self.env['product.packaging'].create({
                    'name': 'QA T316 Otro embalaje', 'product_id': other_product.id, 'qty': packaging.qty,
                })
                receiving_book = Workbook()
                receiving_sheet = receiving_book.active
                receiving_sheet.append([cell.value for cell in sheet[2]])
                receiving_sheet.append(['QA316-RECEP', 'QA316-GUIA', 'QA316-INPUT', '20-11-2026 21:32',
                    species.name, varieties[0].name, 'Cliente', fundo.name, alternate.name,
                    10, 35, 'GRANEL PROCESO', 'CONVENCIONAL', 'N', 'N', 'N', ''])
                data = BytesIO()
                receiving_book.save(data)
                receiving = model.create(dict(defaults, file=base64.b64encode(data.getvalue()),
                    product_id=other_product.id, save_template=False))
                receiving.action_review()
                receiving.alias_ids.filtered(lambda line: line.kind == 'producer').fundo_id = fundo
                receiving.alias_ids.filtered(lambda line: line.kind == 'packaging').packaging_id = alternate
                new_receipt = self.env['stock.picking'].browse(receiving.action_import()['res_id'])
                new_receipt.button_validate()
                new_tag = new_receipt.fruit_tag_line_ids.package_id
                old_tag = corrected.fruit_tag_line_ids.filtered(lambda row: row.variety_id == varieties[0]).package_id
                self.assertEqual(new_tag.step_packaging_id, alternate)
                self.assertEqual(old_tag.step_packaging_id, packaging)

                mixed_book = Workbook()
                mixed_sheet = mixed_book.active
                for row in process.iter_rows(values_only=True):
                    mixed_sheet.append(row)
                mixed_sheet.insert_rows(4)
                mixed_sheet['A3'], mixed_sheet['B3'], mixed_sheet['C3'] = (
                    'QA316-OP', corrected.fruit_guide_number, old_tag.name)
                for col, value in enumerate(('QA316-OP', new_receipt.fruit_guide_number, new_tag.name, 1,
                        'Alias externo productor', species.name, varieties[0].name, 'CONVENCIONAL', 35, 10), 1):
                    mixed_sheet.cell(4, col, value)
                mixed_sheet['A7'], mixed_sheet['B7'] = 'QA316-OP', 'QA316-OUTPUT'
                data = BytesIO()
                mixed_book.save(data)
                importer = self.env['step.external.packing.process.import'].create(dict(
                    values, file=base64.b64encode(data.getvalue())))
                importer.action_review()
                importer.mapping_ids.filtered(lambda line: line.kind == 'packaging').packaging_id = export_packaging
                self.assertFalse(importer.allow_mixed_raw_material)
                importer.accept_mixed_varieties = True
                expected = 'producto' if distinct_product else 'embalaje'
                with self.assertRaisesRegex(UserError, f'un solo {expected}'):
                    importer.action_import()
                importer.allow_mixed_raw_material = True
                importer.action_review()
                self.assertFalse(importer.allow_mixed_raw_material)
                importer.allow_mixed_raw_material = True
                action = importer.action_import()
                mixed_ot = self.env[action['res_model']].search(action['domain'])
                self.assertEqual(mixed_ot.step_packing_input_tag_ids, old_tag | new_tag)
                self.assertTrue(mixed_ot.step_mixed_raw_material)
                self.assertEqual(mixed_ot.raw_product_id.ids, [] if distinct_product else product.ids)
                self.assertEqual(mixed_ot.step_packing_input_kg, 55.5)
                with self.assertRaisesRegex(UserError, 'conserva la confirmación'):
                    mixed_ot.step_mixed_raw_material = False
                company.step_packing_require_contract = False
                self.env['mrp.bom'].create({'product_tmpl_id': result.product_tmpl_id.id})
                mixed_ot.action_step_packing_validate()
                mixed_ot.action_prepare_materials()
                mixed_ot.action_approve_materials()
                mixed_ot.action_step_packing_close()
                self.assertEqual(mixed_ot.state, 'closed')
                self.assertEqual(
                    {tag: (tag.step_tag_line_ids.product_id, tag.step_packaging_id) for tag in (old_tag | new_tag)},
                    {old_tag: (product, packaging), new_tag: (other_product, alternate)},
                )
                self.assertEqual(set(mixed_ot.input_picking_id.move_line_ids.product_id.ids),
                                 set((product | other_product).ids))
                self.assertEqual(set(mixed_ot.input_picking_id.move_line_ids.lot_id.ids),
                                 set((old_tag | new_tag).step_tag_line_ids.lot_id.ids))
                raise UserError('Fin de ensayo T316')

        process_wizard = self.env['step.external.packing.process.import'].create(values)
        process_wizard.action_review()
        self.assertFalse(process_wizard.has_commercial)
        row = {'number': 3, 'tag': 'QA189-TARJA-1', 'guide': 'QA257-GUIA'}
        with self.assertRaisesRegex(UserError, 'Fila 3.*QA189-TARJA-1.*QA189-GUIA.*QA257-GUIA'):
            process_wizard._find_input(row)
        with self.assertRaisesRegex(UserError, 'Fila 3.*QA257-GUIA.*QA257-TARJA'):
            process_wizard._find_input(dict(row, tag='QA257-TARJA'))
        process.append(['FRUTA IQF / MERMAS / BAJO CALIBRE'])
        process.append(['TIPO', None, 'Nº OP', 'LINEA', 'ESPECIE', 'VARIEDAD', 'PRODUCTOR',
                        None, 'Nº BANDEJAS', 'KG BRUTO', 'KG NETO'])
        process.append([5, None, 'QA193-OP5', 1, species.name, varieties[0].name, 'Alias externo productor',
                        None, 2, 1.2, 0.75])
        process.append([5, None, 'QA193-OP5', 1, species.name, varieties[0].name, 'Alias externo productor',
                        None, 1, 0.6, 0.25])
        process.append([None] * 6 + ['>>> TOTAL GENERAL:', None, 3, 1.8, 1])
        process.append([None] * 4 + ['RENDIMIENTO', None, 'ITEM', 'DESCRIPCIÓN', None, 'KILOS', '% RENDIMIENTO'])
        process.append([None] * 6 + [4, 'EXCEDENTE DE FRUTA POR DESHIDRATACIÓN', None, 0.36])
        process.append([None] * 6 + [5, 'SOBRE PESO', None, 0.14])
        stream = BytesIO()
        process_book.save(stream)
        values['file'] = base64.b64encode(stream.getvalue())
        process_wizard.file = values['file']
        process_wizard.action_review()
        self.assertTrue(process_wizard.has_commercial)
        process_wizard.mapping_ids.filtered(lambda line: line.kind == 'packaging').packaging_id = export_packaging
        with self.assertRaises(UserError), self.cr.savepoint():
            process_wizard.action_import()
        commercial_product = self.env['product.product'].create({
            'name': 'QA T193 Comercial IQF', 'is_storable': True,
            'uom_id': kg.id, 'uom_po_id': kg.id, 'tracking': 'lot',
        })
        second_caliber = caliber.copy({'name': 'QA18+', 'code': 'T267-18'})
        detail_book = Workbook()
        detail = detail_book.active
        for row in process.iter_rows(max_row=6, values_only=True):
            detail.append(row)
        detail['K6'], detail['L6'], detail['M6'] = 5, 12, 12
        detail.append([*next(detail.iter_rows(min_row=6, max_row=6, values_only=True))])
        detail['K7'], detail['L7'], detail['M7'], detail['N7'] = 2, 3, 3, second_caliber.name
        detail.append(['FRUTA IQF / MERMA'])
        detail.append(['TIPO', 'FOLIO PALLET', 'Nº OP', 'LINEA', 'ESPECIE', 'VARIEDAD', 'EMBALAJE',
                       'PRODUCTOR', 'Nº BANDEJAS', 'KG BRUTO', 'KG NETO'])
        for kind, folio, gross, net in ((2, 'T267-IQF', 2.2, 2), (3, 'T267-MERMA', 3.25, 3)):
            detail.append([kind, folio, 'QA193-OP5', 1, species.name, varieties[0].name, 'Caja externa',
                           'Alias externo productor', 1, gross, net])
        detail.append(['Rendimiento'])
        detail.append(['Descripción', 'Kilos'])
        detail.append(['Fruta comercial IQF', 2])
        detail.append(['Desecho', 3])

        def detailed_wizard():
            data = BytesIO()
            detail_book.save(data)
            wizard = self.env['step.external.packing.process.import'].create(dict(
                values, file=base64.b64encode(data.getvalue()), commercial_product_id=commercial_product.id))
            wizard.action_review()
            wizard.mapping_ids.filtered(lambda line: line.kind == 'packaging').packaging_id = export_packaging
            return wizard

        detail['B15'] = 4
        with self.assertRaisesRegex(UserError, 'desecho.*Rendimiento'):
            detailed_wizard()
        detail['B15'] = 3
        detail['N7'] = caliber.name
        with self.assertRaisesRegex(UserError, 'calibres distintos'), self.cr.savepoint():
            detailed_wizard().action_import()
        detail['N7'] = second_caliber.name
        with self.assertRaisesRegex(UserError, '^Fin de ensayo T267$'), self.cr.savepoint():
            wizard = detailed_wizard()
            self.assertTrue(wizard.has_commercial)
            action = wizard.action_import()
            mixed_order = self.env[action['res_model']].search(action['domain'])
            tags = mixed_order.step_packing_output_tag_ids
            self.assertEqual(set(tags.mapped('name')), {'T193-PALLET-C1', 'T193-PALLET-C2', 'T267-IQF'})
            mixed = tags.filtered(lambda tag: tag.step_external_pallet_folio == 'T193-PALLET')
            self.assertEqual(set(mixed.mapped('fruit_caliber_id').ids), {caliber.id, second_caliber.id})
            self.assertEqual(sum(mixed.mapped('step_actual_boxes')), 7)
            self.assertEqual(mixed_order.step_packing_export_kg, 15)
            self.assertEqual(mixed_order.step_packing_commercial_kg, 2)
            self.assertEqual(mixed_order.step_packing_waste_kg, 3)
            self.assertEqual(mixed_order.step_packing_loss_kg, 0.5)
            waste = mixed_order.step_external_waste_ids
            self.assertEqual(waste.name, 'T267-MERMA')
            self.assertEqual(waste.packaging_id, export_packaging)
            self.assertEqual(waste.gross_kg, 3.25)
            self.assertEqual(waste.net_kg, 3)
            self.assertFalse(tags.quant_ids)
            with self.assertRaises(UserError) as conflict, self.cr.savepoint():
                wizard.action_import()
            message = str(conflict.exception)
            self.assertIn('Fila 6, OP QA193-OP5, línea 1, Fruta embalada.', message)
            self.assertIn('Fila 7, OP QA193-OP5, línea 1, Fruta embalada.', message)
            self.assertIn('Pallet T193-PALLET (folio de salida T193-PALLET-C1)', message)
            self.assertIn('Pallet T193-PALLET (folio de salida T193-PALLET-C2)', message)
            self.assertIn('Fila 10, OP QA193-OP5, línea 1, Fruta IQF / Merma.', message)
            self.assertIn('Folio de salida T267-IQF. En Odoo: tarja N T267-IQF.', message)
            company.step_packing_require_contract = False
            self.env['mrp.bom'].create({'product_tmpl_id': result.product_tmpl_id.id})
            mixed_order.action_step_packing_validate()
            mixed_order.action_prepare_materials()
            mixed_order.action_approve_materials()
            mixed_order.action_step_packing_close()
            self.assertEqual(mixed_order.step_packing_waste_kg, 3)
            self.assertEqual(mixed_order.step_packing_loss_kg, 0.5)
            self.assertEqual(set(mixed_order.output_picking_id.move_line_ids.result_package_id.ids), set(tags.ids))
            self.assertFalse(self.env['stock.quant.package'].search([('name', '=', waste.name)]))
            raise UserError('Fin de ensayo T267')
        process_wizard.commercial_product_id = commercial_product
        process_wizard.action_import()
        order = self.env['step.packing.production'].search([('step_external_process_folio', '=', 'QA193-OP5'),
                                                            ('packing_partner_id', '=', packing.id)])
        self.assertEqual(order.state, 'created')
        self.assertEqual(order.step_packing_input_tag_ids, lines[0].package_id)
        output = order.step_packing_output_tag_ids.filtered(lambda tag: tag.step_tag_kind == 'E')
        self.assertEqual(output.name, 'T193-PALLET')
        self.assertEqual(output.step_tag_line_ids.boxes, 8)
        self.assertEqual(output.step_tag_line_ids.kilos, 18)
        self.assertEqual(output.step_external_pallet_export_kg, 18.36)
        self.assertFalse(output.quant_ids)
        commercial = order.step_packing_output_tag_ids.filtered(lambda tag: tag.step_tag_kind == 'N')
        self.assertEqual(commercial.name, 'QA193-OP5')
        self.assertEqual(commercial.step_packing_result, 'commercial')
        self.assertEqual(commercial.step_tag_line_ids.product_id, commercial_product)
        self.assertEqual(commercial.step_tag_line_ids.boxes, 3)
        self.assertEqual(commercial.step_tag_line_ids.quantity, 1)
        self.assertEqual(commercial.step_tag_line_ids.kilos, 1)
        self.assertFalse(commercial.quant_ids)
        self.assertEqual(order.step_packing_input_kg, 20.5)
        self.assertEqual(order.step_packing_commercial_kg, 1)
        self.assertEqual(order.step_packing_overweight_kg, 0.5)
        self.assertEqual(order.step_packing_loss_kg, 1)
        another_process = process_wizard.copy(dict(values, commercial_product_id=commercial_product.id))
        another_process.action_review()
        self.assertEqual(another_process.mapping_ids.packaging_id, export_packaging)
        with self.assertRaises(UserError), self.cr.savepoint():
            another_process.action_import()

        with self.assertRaisesRegex(UserError, 'QA269-OP.*\nFila 3, tarja QA189-TARJA-1'), self.cr.savepoint():
            for row_number in (3, 6, 9, 10):
                column = 1 if row_number in (3, 6) else 3
                process.cell(row_number, column, 'QA269-OP')
            process['B6'] = 'QA269-PALLET'
            attempted_file = BytesIO()
            process_book.save(attempted_file)
            conflict = process_wizard.copy({
                'file': base64.b64encode(attempted_file.getvalue()),
                'commercial_product_id': commercial_product.id,
            })
            conflict.action_review()
            conflict.action_import()

        company.step_packing_require_contract = False
        self.env['mrp.bom'].create({'product_tmpl_id': result.product_tmpl_id.id})
        order.action_step_packing_validate()
        order.action_prepare_materials()
        order.action_approve_materials()
        order.action_step_packing_close()
        self.assertEqual(output.step_tag_state, 'validated')
        pallet_type = self.env['stock.package.type'].create({
            'name': 'QA T202 pallet 10 cajas', 'step_export_boxes_per_pallet': 10,
        })
        process.delete_rows(7, process.max_row - 6)

        same_variety_line = independent.fruit_tag_line_ids.filtered(lambda row: row.variety_id == varieties[1])
        same_variety_line.variety_id = varieties[0]
        independent.button_validate()

        def next_process(folio, boxes, reported_kg, pallet, output_boxes, *, source_line=same_variety_line,
                         output_caliber=caliber, accept_mixed=False, overweight=0):
            process.delete_rows(7, max(process.max_row - 6, 1))
            variety = source_line.variety_id.name
            guide = source_line.picking_id.fruit_guide_number
            for col, value in {1: folio, 2: guide, 3: source_line.package_id.name, 7: variety,
                               9: reported_kg, 10: boxes}.items():
                process.cell(3, col, value)
            for col, value in {1: folio, 2: pallet, 7: variety, 11: output_boxes,
                               12: output_boxes * 2.25, 13: output_boxes * 2.30,
                               14: output_caliber.name}.items():
                process.cell(6, col, value)
            if overweight:
                process.append(['Rendimiento'])
                process.append(['Descripción', 'Kilos'])
                process.append(['Sobre peso', overweight])
            file = BytesIO()
            process_book.save(file)
            wizard = self.env['step.external.packing.process.import'].create(dict(
                values, file=base64.b64encode(file.getvalue()), pallet_type_id=pallet_type.id))
            wizard.action_review()
            wizard.accept_mixed_varieties = accept_mixed
            action = wizard.action_import()
            return self.env[action['res_model']].search(action['domain'])

        with self.assertRaisesRegex(UserError, 'Fin de ensayo T268'), self.cr.savepoint():
            other_receipt = receipts.filtered(lambda row: row.fruit_fundo_id == other_grower_farm)
            other_receipt.button_validate()
            addition = next_process('QA268-OP6', 12, 25, output.name, 2,
                                    source_line=other_receipt.fruit_tag_line_ids, output_caliber=second_caliber)
            component = addition.step_packing_output_tag_ids
            self.assertEqual(component.step_external_completion_of_id, output)
            self.assertEqual(component.step_producer_id, other_grower)
            self.assertEqual(component.fruit_caliber_id, second_caliber)
            addition.action_step_packing_validate()
            addition.action_prepare_materials()
            addition.action_approve_materials()
            addition.action_step_packing_close()
            pallet = component.step_external_completed_id
            self.assertEqual(pallet.name, output.name)
            self.assertEqual(pallet.step_tag_state, 'validated')
            self.assertEqual(pallet.step_composition, 'mixed')
            self.assertEqual(pallet.step_filling, 'complete')
            self.assertFalse(pallet.step_producer_id)
            self.assertFalse(pallet.fruit_caliber_id)
            self.assertFalse(pallet.fundo_id)
            self.assertEqual(pallet.step_actual_boxes, 10)
            self.assertAlmostEqual(pallet.step_actual_kg, 22.5)
            self.assertEqual(sum(pallet.quant_ids.mapped('quantity')), 10)
            self.assertEqual(
                {(row.producer_id, row.step_external_source_caliber_id, row.step_external_source_ot_id, row.boxes)
                 for row in pallet.step_tag_line_ids},
                {(producer, caliber, order, 8), (other_grower, second_caliber, addition, 2)},
            )
            self.assertFalse((output | component).quant_ids.filtered('quantity'))
            self._check_mixed_caliber_settlement(pallet, season, result, producer, other_grower)
            raise UserError('Fin de ensayo T268')

        with self.assertRaises(UserError) as conflict, self.cr.savepoint():
            next_process('QA268-OTRA-VARIEDAD', 12, 25, output.name, 2, source_line=lines[1])
        message = str(conflict.exception)
        self.assertIn('QA268-OTRA-VARIEDAD, línea 1', message)
        self.assertIn(f'Fila 6, folio {output.name}', message)
        self.assertIn(f'variedad en el pallet {varieties[0].name} y en el aporte {varieties[1].name}', message)
        self.assertFalse(order.search_count([('step_external_process_folio', '=', 'QA268-OTRA-VARIEDAD')]))

        with self.assertRaisesRegex(UserError, 'Fin de ensayo T313'), self.cr.savepoint():
            mixed_order = next_process('QA313-MEZCLA', 12, 25, output.name, 2,
                                       source_line=lines[1], accept_mixed=True)
            component = mixed_order.step_packing_output_tag_ids
            self.assertEqual(component.step_external_completion_of_id, output)
            self.assertEqual(component.step_external_accepted_variety_ids, varieties[0] | varieties[1])
            with self.assertRaises(UserError), self.cr.savepoint():
                component.step_external_accepted_variety_ids = [Command.clear()]
            mixed_order.action_step_packing_validate()
            mixed_order.action_prepare_materials()
            mixed_order.action_approve_materials()
            mixed_order.action_step_packing_close()
            mixed_pallet = component.step_external_completed_id
            self.assertEqual(mixed_pallet.name, output.name)
            self.assertEqual(mixed_pallet.step_external_variety_ids, varieties[0] | varieties[1])
            self.assertFalse(mixed_pallet.variedad_id)
            self.assertEqual({line.step_external_source_variety_id: (line.boxes, line.kilos)
                              for line in mixed_pallet.step_tag_line_ids},
                             {varieties[0]: (8, 18), varieties[1]: (2, 4.5)})
            self.assertEqual(sum(mixed_pallet.quant_ids.mapped('quantity')), 10)
            shipment = self.env['step.export.export'].new({'tag_ids': [Command.link(mixed_pallet.id)]})
            shipment.sales_program_id = self.env['step.export.sales.program'].new({
                'forbidden_variety_ids': [Command.link(varieties[1].id)],
            })
            with self.assertRaisesRegex(ValidationError, 'variedad restringida'):
                shipment._check_tag_load()
            settlement_line = self.env['step.export.receiver.settlement.line'].new()
            settlement_line.shipment_id = shipment
            with self.assertRaisesRegex(ValidationError, 'asignación por variedad'):
                settlement_line._check_grade_detail()
            raise UserError('Fin de ensayo T313')

        source = same_variety_line.package_id
        with self.assertRaisesRegex(UserError, 'capacidad'), self.cr.savepoint():
            next_process('QA202-OP6', 12, 25, output.name, 3,
                         source_line=lines[1], accept_mixed=True)
        quant = output.quant_ids
        self.env['stock.quant']._update_reserved_quantity(
            quant.product_id, quant.location_id, 1, lot_id=quant.lot_id, package_id=output, strict=True)
        with self.assertRaisesRegex(UserError, 'sin reservas'), self.cr.savepoint():
            next_process('QA202-OP6', 12, 25, output.name, 2)
        self.env['stock.quant']._update_reserved_quantity(
            quant.product_id, quant.location_id, -1, lot_id=quant.lot_id, package_id=output, strict=True)
        self.assertFalse(source.step_external_remainder_id)
        with self.assertRaises(UserError) as ctx, self.cr.savepoint():
            next_process('QA398-OP', 12, 25, output.name, 2, overweight=21)
        message = str(ctx.exception)
        for part in ('Entrada calculada: 24.60 kg', 'Salida total: 25.50 kg',
                     'Merma: -0.90 kg', 'Excel 25.00 kg', 'Odoo 24.60 kg',
                     '41.00 kg / 20 cajas', 'sobrepeso: 21.00 kg', 'exportación: 4.50 kg'):
            self.assertIn(part.lower(), message.lower())
        self.assertFalse(self.env['step.packing.production'].search_count([
            ('step_external_process_folio', '=', 'QA398-OP')]))
        self.assertEqual(output.step_actual_boxes, 8)
        multi = next_process('QA202-OP6', 12, 25, output.name, 2)
        application = multi.step_external_input_ids
        self.assertEqual(application.original_id, source)
        self.assertEqual(application.reported_kg, 25)
        self.assertAlmostEqual(application.kilos, 24.6)
        self.assertAlmostEqual(multi.step_packing_input_kg, 24.6)
        self.assertEqual(source.quant_ids.quantity, 41)
        self.assertEqual(output.step_actual_boxes, 8)
        with self.assertRaisesRegex(UserError, 'Conserve'):
            multi.step_packing_input_tag_ids = [Command.unlink(source.id)]
        multi.action_step_packing_validate()
        self.assertEqual(application.consumed_id, multi.step_packing_input_tag_ids)
        self.assertEqual(source.step_external_remainder_id.step_actual_boxes, 8)
        self.assertAlmostEqual(source.step_external_remainder_id.step_actual_kg, 16.4)
        remaining = source.step_external_remainder_id
        mutable_source = source.with_context(_external_multitag=IMPORT)
        mutable_source.step_external_remainder_id = False
        split_row = {'tag': source.name, 'guide': independent.fruit_guide_number, 'number': 3, 'boxes': 8, 'kilos': 16.4}
        self.assertEqual(process_wizard._find_input(split_row), (source, remaining))
        with self.assertRaisesRegex(UserError, 'Indique el folio de la parte vigente'):
            process_wizard._find_input(dict(split_row, kilos=16))
        mutable_source.step_external_remainder_id = remaining
        multi.action_prepare_materials()
        multi.action_approve_materials()
        multi.action_step_packing_close()
        combined = output.step_external_completed_id
        self.assertEqual(combined.name, output.name)
        self.assertEqual(combined.step_tag_state, 'validated')
        self.assertEqual(combined.step_filling, 'complete')
        self.assertEqual(combined.step_actual_boxes, 10)
        self.assertEqual(sum(combined.quant_ids.mapped('quantity')), 10)
        self.assertEqual(combined.step_tag_line_ids.step_external_source_ot_id, order | multi)
        self.assertEqual(combined.step_tag_line_ids.step_external_source_variety_id, varieties[0])
        self.assertEqual(combined.step_producer_id, producer)
        self.assertEqual(combined.fruit_caliber_id, caliber)
        self.assertEqual(combined.variedad_id, varieties[0])
        self.assertEqual(order.step_packing_export_kg, 18)
        self.assertEqual(multi.step_packing_export_kg, 4.5)
        self.assertEqual(output.step_tag_state, 'repalletized')
        self.assertEqual(multi.step_packing_output_tag_ids.step_tag_state, 'repalletized')
        self.assertAlmostEqual(source.step_external_remainder_id.quant_ids.quantity, 16.4)
        source.invalidate_recordset()
        self.assertEqual(source.step_stock_original_qty, 41)
        self.assertAlmostEqual(source.step_stock_processed_qty, 24.6)
        self.assertEqual(source.step_stock_repacked_qty, 0)
        self.assertEqual(source.step_stock_dispatched_qty, 0)
        self.assertAlmostEqual(source.step_stock_available_qty, 16.4)
        self.assertEqual(source.step_stock_balance_ids, remaining)
        self.assertEqual(source.step_stock_processed_tag_ids, application.consumed_id)
        self.assertEqual(application.consumed_id.step_stock_process_ot_id, multi)
        self.assertEqual(application.consumed_id.step_actual_boxes, 12)
        self.assertAlmostEqual(application.consumed_id.step_actual_kg, 24.6)
        self.assertEqual(output.step_stock_available_qty, 0)
        self.assertEqual(output.step_stock_repacked_qty, 8)
        self.assertEqual(combined.step_stock_available_qty, 10)
        from odoo.tools.safe_eval import safe_eval
        stock_action = self.env.ref('step_packing_ticket_revision.fruit_stock_history_action')
        selected = source | remaining | application.consumed_id | output | combined
        results = selected.search(safe_eval(stock_action.domain, {'allowed_company_ids': self.env.companies.ids}) + [('id', 'in', selected.ids)])
        self.assertEqual(results, source | output | combined)
        with self.assertRaisesRegex(UserError, 'cajas disponibles'), self.cr.savepoint():
            next_process('QA202-OP7', 9, 18, 'QA202-NUEVO', 1)
        last = next_process('QA202-OP7', 8, 16, 'QA202-NUEVO', 1)
        self.assertEqual(last.step_packing_input_tag_ids, source.step_external_remainder_id)
        self.assertAlmostEqual(last.step_packing_input_kg, 16.4)

    def _check_mixed_caliber_settlement(self, pallet, season, product, producer, other_grower):
        company = self.env.company
        receiver = self.env['res.partner'].create({
            'name': 'QA T268 Recibidor', 'step_export_receiver': True,
            'country_id': self.env.ref('base.us').id, 'l10n_cl_sii_taxpayer_type': '4',
        })
        program = self.env['step.export.sales.program'].create({
            'name': 'QA T268 Programa', 'partner_id': receiver.id, 'season_id': season.id,
            'species_id': pallet.especie_id.id, 'product_id': product.id,
            'package_type_id': pallet.package_type_id.id, 'date_start': '2026-11-02', 'date_end': '2026-11-09',
            'pallets_per_container': 1, 'boxes_per_pallet': 10, 'kg_per_box': 2.25, 'rate_to_usd': 1,
            'line_ids': [Command.create({'week_start': '2026-11-02', 'container_qty': 1, 'price_per_kg': 5})],
        })
        program.action_validate()
        program.action_activate()
        shipment = self.env['step.export.export'].create({
            'name': 'QA T268 Embarque', 'sales_program_id': program.id, 'date': '2026-11-03',
            'line_ids': [Command.create({'product_id': product.id, 'pallet_qty': 1,
                                        'boxes_per_pallet': 10, 'kg_per_box': 2.25})],
        })
        shipment.write({'state': 'invoiced', 'tag_ids': [Command.link(pallet.id)]})
        account = self.env['account.account'].search([
            ('company_ids', 'in', company.id), ('account_type', '=', 'income')], limit=1)
        journal = self.env['account.journal'].search([
            ('company_id', '=', company.id), ('type', '=', 'sale')], limit=1)
        invoice = self.env['account.move'].create({
            'move_type': 'out_invoice', 'partner_id': receiver.id, 'journal_id': journal.id,
            'currency_id': self.env.ref('base.USD').id, 'invoice_date': '2026-11-03',
            'step_export_shipment_id': shipment.id,
            'invoice_line_ids': [Command.create({'name': 'QA T268 Fruta', 'quantity': 1, 'price_unit': 90,
                                                'account_id': account.id, 'tax_ids': [Command.clear()]})],
        })
        if 'l10n_latam_document_type_id' in invoice._fields and company.country_id.code == 'CL':
            invoice.l10n_latam_document_type_id = self.env['l10n_latam.document.type'].search([
                ('code', '=', '110')], limit=1)
        invoice.action_post()

        for mode in ('individual', 'pool'):
            with self.assertRaisesRegex(UserError, 'Fin liquidación T268'), self.cr.savepoint():
                settlement = self.env['step.export.receiver.settlement'].create({
                    'receiver_id': receiver.id, 'sales_program_id': program.id, 'rate_to_usd': 1,
                    'date': '2026-11-20', 'producer_price_mode': mode,
                    'line_ids': [Command.create({'shipment_id': shipment.id, 'invoice_id': invoice.id,
                                                'sales_amount': 90, 'expenses_usd': 0})],
                })
                with self.assertRaisesRegex(ValidationError, 'Distribuir por calibre'), self.cr.savepoint():
                    settlement.action_validate()
                settlement.action_prepare_grade_lines()
                grades = {row.kg_qty: row for row in settlement.line_ids.grade_line_ids}
                self.assertEqual(set(grades), {18, 4.5})
                self.assertEqual(grades[18].tag_ids, pallet)
                self.assertEqual(grades[4.5].tag_ids, pallet)
                self.assertNotEqual(grades[18].caliber_id, grades[4.5].caliber_id)
                with self.assertRaisesRegex(ValidationError, 'deben coincidir'), self.cr.savepoint():
                    grades[18].kg_qty = 17
                    grades[4.5].kg_qty = 5.5
                    settlement.action_validate()
                grades[18].sales_amount = 54
                grades[4.5].sales_amount = 36
                settlement.action_validate()
                self.assertEqual(shipment.state, 'settled')
                amounts = {row.producer_id: (row.line_ids.kg_qty, row.line_ids.allocated_fob_usd)
                           for row in settlement.producer_settlement_ids}
                self.assertEqual(amounts, {producer: (18, 54), other_grower: (4.5, 36)})
                self.assertAlmostEqual(settlement.total_fob_usd, 90)
                raise UserError('Fin liquidación T268')
