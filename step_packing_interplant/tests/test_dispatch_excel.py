from base64 import b64encode
from datetime import date
from io import BytesIO

from openpyxl import Workbook

from odoo import Command
from odoo.exceptions import UserError
from odoo.tests import tagged
from odoo.addons.step_packing_dispatch.tests.test_dispatch import DispatchCase
from ..dispatch_excel import HEADERS, read_groups


@tagged('post_install', '-at_install')
class DispatchExcelCase(DispatchCase):
    def _xlsx(self, rows):
        book = Workbook()
        sheet = book.active
        sheet.append(['Packing List y despacho'])
        sheet.append(HEADERS)
        for row in rows:
            sheet.append(row)
        stream = BytesIO()
        book.save(stream)
        return stream.getvalue()

    def _first_row(self, tag, packing_number, shipment_number, guide_number):
        return [packing_number, date(2026, 11, 24), shipment_number, guide_number,
                'Aéreo', self.receiver.name, self.origin.name, self.country.name, self.destination.name,
                self.env.company.name, None, self.producer.name, self.species.name, None,
                self.product.name, self.packaging.name, 1, 10, 5, self.kind.name,
                str(self.reason.code), 'Planta QA', 'QA1234', self.driver.name, self.receiver.name,
                None, tag.name, 10, 50]

    def _setup_wizard(self):
        self.fixture()
        matrix = self.env.company
        branch = self.env['res.company'].create({'name': 'QA import source', 'parent_id': matrix.id})
        self.env.user.company_ids |= branch
        branch.dispatch_dte_provider = 'third_party'
        self.receiver.write({'step_export': True, 'step_carga': True})
        self.driver = self.env['res.partner'].create({'name': 'QA import driver', 'step_chofer': True})
        self.country = self.env.ref('base.cn')
        self.origin = self.env['l10n_cl.customs_port'].create({'name': 'QA import origin', 'code': 999999981, 'country_id': self.env.ref('base.cl').id})
        self.destination = self.env['l10n_cl.customs_port'].create({'name': 'QA import destination', 'code': 999999982, 'country_id': self.country.id})
        self.reason = self.env.ref('step_dispatch_guide.transfer_reason_8')
        self.kind = self.env['step.freight.dispatch.type'].with_company(branch).create({'name': 'QA import shipment',
                       'step_recipient_kind': 'shipment', 'company_ids': [Command.set(branch.ids)]})
        package_type = self.env['stock.package.type'].create({'name': 'QA import pallet'})
        self.program = self.env['step.export.sales.program'].create({'name': 'QA import program', 'state': 'current',
            'partner_id': self.receiver.id, 'species_id': self.species.id, 'season_id': self.season.id,
            'product_id': self.product.id, 'packaging_id': self.packaging.id, 'package_type_id': package_type.id,
            'date_start': date(2026, 11, 1), 'date_end': date(2026, 12, 31)})
        self.env = self.env(context=dict(self.env.context, allowed_company_ids=[branch.id, matrix.id]))
        self.location = self.env['stock.warehouse'].search([('company_id', '=', branch.id)], limit=1).lot_stock_id
        self.shipment.write({'state': 'validated', 'transport_type': 'air', 'origin_port_id': self.origin.id,
                             'destination_port_id': self.destination.id, 'destination_country_id': self.country.id})
        return matrix

    def test_excel_new_matrix_shipment_branch_dispatch_and_retry(self):
        matrix = self._setup_wizard()
        a = self.tag('QA384-excel-a')
        b = self.tag('QA384-excel-b')
        c = self.tag('QA384-excel-c')
        first = self._first_row(a, 'QA384-PL1', 'QA384-NEW', 'QA384-G1')
        second = [None] * 26 + [b.name, 10, 50]
        third = self._first_row(c, 'QA384-PL2', self.shipment.shipment_number, 'QA384-G2')
        data = self._xlsx([first, second, third])
        wizard = self.env['step.packing.dispatch.excel'].create({'file': b64encode(data), 'filename': 'qa.xlsx',
            'sales_program_id': self.program.id, 'destination_address': 'QA airport'})
        self.assertEqual(self.env.ref('step_packing_interplant.dispatch_excel_menu').action.res_model, wizard._name)
        self.assertIn('file', wizard.get_view(view_type='form')['arch'])
        wizard.action_preview()
        result = wizard.action_import()
        lists = self.env['step.export.packing.list'].search(result['domain'])
        self.assertEqual(len(lists), 2)
        self.assertEqual(lists.company_id, matrix)
        self.assertEqual(lists.guide_id.company_id, self.env.company)
        self.assertEqual(set(lists.guide_id.mapped('state')), {'confirmed'})
        self.assertEqual(set(lists.guide_id.picking_id.mapped('state')), {'done'})
        self.assertEqual(lists.tag_ids, a | b | c)
        new = lists.filtered(lambda packing: packing.name == 'QA384-PL1').shipment_id
        self.assertEqual(new.shipment_number, 'QA384-NEW')
        self.assertEqual(new.company_id, matrix)
        self.assertEqual(new.state, 'validated')
        self.assertEqual((new.box_qty, new.kg_qty), (20, 100))
        self.assertEqual(set((a | b | c).mapped('step_tag_state')), {'dispatched'})
        self.assertEqual(self.env['step.export.packing.list'].search(wizard.action_import()['domain']), lists)

    def test_excel_checks_rows_before_moving_stock(self):
        self._setup_wizard()
        tag = self.tag('QA384-excel-invalid')
        row = self._first_row(tag, 'QA384-PL-INVALID', 'QA384-INVALID', 'QA384-G-INVALID')
        with self.assertRaisesRegex(ValueError, 'tarja repetida'):
            read_groups(self._xlsx([row, [None] * 26 + [tag.name, 10, 50]]))
        row[28] = 51
        wizard = self.env['step.packing.dispatch.excel'].create({'file': b64encode(self._xlsx([row])), 'filename': 'qa.xlsx',
            'destination_address': 'QA airport'})
        with self.assertRaisesRegex(UserError, 'cajas o kilos'):
            wizard.action_preview()
        self.assertEqual(tag.step_tag_state, 'validated')
        self.assertFalse(self.env['step.dispatch.guide'].search([('external_folio', '=', row[3])]))

    def test_excel_reports_all_existing_shipment_differences(self):
        self._setup_wizard()
        tag = self.tag('QA384-excel-differences')
        row = self._first_row(tag, 'QA384-PL-DIFF', self.shipment.shipment_number, 'QA384-G-DIFF')
        wizard = self.env['step.packing.dispatch.excel'].create({'file': b64encode(self._xlsx([row])),
            'filename': 'qa.xlsx', 'destination_address': 'QA airport'})
        wizard.action_preview()
        self.shipment.write({'state': 'draft', 'origin_port_id': False,
                             'destination_port_id': False, 'transport_type': 'sea'})
        with self.assertRaises(UserError) as caught:
            wizard.action_import()
        message = str(caught.exception)
        for fragment in ('Estado del embarque', 'Instructivo', 'Validado', 'Puerto de embarque',
                         'Puerto de destino', self.origin.display_name, self.destination.display_name,
                         'Sin informar', 'Tipo de embarque', 'Marítimo', 'Aéreo'):
            self.assertIn(fragment, message)
        self.assertNotIn('Temporada', message)
        self.assertNotIn('Especie', message)
        self.assertEqual(tag.step_tag_state, 'validated')
        self.assertFalse(self.env['step.dispatch.guide'].search([('external_folio', '=', row[3])]))
        self.shipment.write({'state': 'validated', 'origin_port_id': self.origin.id,
                             'destination_port_id': self.destination.id, 'transport_type': 'air'})
        result = wizard.action_import()
        self.assertEqual(self.env['step.export.packing.list'].search(result['domain']).tag_ids, tag)
