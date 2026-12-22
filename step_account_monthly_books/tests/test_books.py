from datetime import date
from io import BytesIO
from xml.etree import ElementTree
from zipfile import ZipFile

from odoo import Command
from odoo.addons.account.tests.common import AccountTestInvoicingCommon
from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged
from odoo.tests.common import new_test_user


@tagged('post_install', '-at_install')
class TestMonthlyBooks(AccountTestInvoicingCommon):
    def tax(self, name, amount, code, kind='purchase'):
        return self.env['account.tax'].create({
            'name': name,
            'amount': amount,
            'amount_type': 'percent',
            'type_tax_use': kind,
            'l10n_cl_sii_code': code,
            'company_id': self.env.company.id,
        })

    def invoice(self, move_type, document, lines, day=date(2026, 10, 12), post=True, accounting_day=None):
        # Produce real posted tax balances with the test chart and no electronic
        # issuance. Set the Chilean document code for the reporting fixture.
        move = self.env['account.move'].create({
            'move_type': move_type,
            'invoice_date': day,
            'date': accounting_day or day,
            'partner_id': self.partner_a.id,
            'invoice_line_ids': [Command.create({
                'name': 'Item',
                'quantity': 1,
                'price_unit': value,
                'tax_ids': [Command.set(taxes.ids)],
            }) for value, taxes in lines],
        })
        if post:
            move.action_post()
            move.l10n_latam_document_type_id = self.env.ref('l10n_cl.' + document)
        return move

    def book(self, kind):
        return self.env['step.account.monthly.book'].create({'book': kind, 'month': '10', 'year': 2026})

    def test_purchases_posted_amounts_and_refund(self):
        vat = self.tax('VAT', 19, 14)
        withheld = self.tax('VAT withheld on berries', -14, 48)
        specific = self.tax('Specific tax', 11, 28)
        empty = self.env['account.tax']
        invoice = self.invoice('in_invoice', 'dc_a_f_dte', [(100000, vat | withheld | specific), (10000, empty)])
        refund = self.invoice('in_refund', 'dc_nc_f_dte', [(10000, vat)], day=date(2026, 10, 13))
        self.invoice('in_invoice', 'dc_a_f_dte', [(3000, vat)], post=False)
        self.invoice('in_invoice', 'dc_a_f_dte', [(4000, vat)], day=date(2026, 11, 1))
        wizard = self.book('purchases')
        self.assertEqual(wizard._moves().ids, [invoice.id, refund.id])
        self.assertEqual(wizard._row(1, invoice)[8:16],
                         (10000, 100000, 11000, 19000, 140000, 14000, 5000, 126000))
        self.assertEqual(wizard._row(2, refund)[8:16],
                         (0, -10000, 0, -1900, -11900, 0, None, -11900))
        with ZipFile(BytesIO(wizard._xlsx())) as xlsx:
            sheet = ElementTree.fromstring(xlsx.read('xl/worksheets/sheet1.xml'))
        ns = {'m': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}
        total = sheet.find(".//m:c[@r='P8']", ns)
        self.assertEqual(total.find('m:f', ns).text, 'SUM(P6:P7)')
        self.assertEqual(float(total.find('m:v', ns).text), 114100)

    def test_sales_and_fee_books(self):
        vat = self.tax('Sales VAT', 19, 14, 'sale')
        retention = self.tax('Fees withholding', -15.25, 15)
        empty = self.env['account.tax']
        sale = self.invoice('out_invoice', 'dc_a_f_dte', [(100000, vat)])
        taxed = self.invoice('in_invoice', 'dc_m_d_dtn', [(100000, retention)])
        exempt = self.invoice('in_invoice', 'dc_m_d_dtn', [(10000, empty)], day=date(2026, 10, 13))
        sales = self.book('sales')
        self.assertEqual(sales._moves(), sale)
        self.assertEqual(sales._row(1, sale)[7:13], (100000, 19000, 119000, 0, None, 119000))
        fees = self.book('fees')
        self.assertEqual(fees._moves(), taxed + exempt)
        self.assertEqual(fees._row(1, taxed)[7:11], (0, 100000, 15250, 84750))
        self.assertEqual(fees._row(2, exempt)[7:11], (10000, 10000, 0, 10000))
        self.assertFalse(self.book('purchases')._moves())
        self.assertEqual(fees.action_download()['target'], 'download')

    def test_optional_entries_and_totals_match_posted_journal_items(self):
        vat = self.tax('October VAT', 19, 14)
        bill = self.invoice('in_invoice', 'dc_a_f_dte', [(1000, vat), (2000, vat)],
                            day=date(2026, 9, 30), accounting_day=date(2026, 10, 1))
        credit = self.invoice('in_refund', 'dc_nc_f_dte', [(500, vat)])
        self.invoice('in_invoice', 'dc_a_f_dte', [(500, vat)], post=False)
        self.invoice('in_invoice', 'dc_m_d_dtn', [(900, self.env['account.tax'])])
        wizard = self.book('purchases')
        self.assertEqual(wizard._moves(), bill + credit)
        self._assert_accounting_book(wizard, bill + credit, [(3000, 0, 570, 3570), (-500, 0, -95, -595)])

    def test_sales_accounting_follows_invoice_date_and_keeps_posted_refund_signs(self):
        vat = self.tax('October sales VAT', 19, 14, 'sale')
        empty = self.env['account.tax']
        self.invoice('out_invoice', 'dc_a_f_dte', [(200, vat)],
                     day=date(2026, 9, 30), accounting_day=date(2026, 10, 1))
        sale = self.invoice('out_invoice', 'dc_a_f_dte', [(10000, vat), (300, empty)],
                            day=date(2026, 10, 1), accounting_day=date(2026, 11, 1))
        refund = self.invoice('out_refund', 'dc_nc_f_dte', [(1000, vat)],
                              day=date(2026, 10, 13), accounting_day=date(2026, 11, 2))
        self.invoice('out_invoice', 'dc_a_f_dte', [(800, vat)], post=False)
        self.invoice('in_invoice', 'dc_a_f_dte', [(100, empty)])
        self.assertEqual((sale.invoice_date, sale.date), (date(2026, 10, 1), date(2026, 11, 1)))
        self.assertEqual((refund.invoice_date, refund.date), (date(2026, 10, 13), date(2026, 11, 2)))
        (sale + refund).invoice_user_id = self.env.user
        wizard = self.book('sales')
        self.assertEqual(wizard._moves(), sale + refund)
        self._assert_accounting_book(wizard, sale + refund, [(10000, 300, 1900, 12200), (-1000, 0, -190, -1190)])

    def _assert_accounting_book(self, wizard, moves, expected_amounts):
        action = wizard.action_open_accounting()
        self.assertEqual(action['type'], 'ir.actions.act_window')
        self.assertEqual(action['res_model'], 'account.move')
        first_view = action['views'][0][1] if action.get('views') else action['view_mode'].split(',')[0]
        self.assertEqual(first_view, 'list')
        self.assertEqual(self.env['account.move'].search(action['domain'], order='invoice_date, name, id'), moves)
        for key in ('create', 'edit', 'delete', 'import_enabled'):
            self.assertIs(action['context'][key], False)
        self.assertEqual(action['context']['book_kind'], wizard.book)
        self.assertEqual(action['views'][0][0], self.env.ref('step_account_monthly_books.view_book_move_list').id)
        for move in moves:
            entries = move.action_step_book_entries()
            self.assertEqual(entries['res_model'], 'account.move.line')
            self.assertEqual(set(self.env['account.move.line'].search(entries['domain']).ids),
                             set(move.line_ids.filtered('account_id').ids))
            self.assertEqual(move.step_book_difference, 0)
        with ZipFile(BytesIO(wizard._xlsx())) as regular:
            self.assertNotIn('xl/worksheets/sheet2.xml', regular.namelist())
            original = regular.read('xl/worksheets/sheet1.xml')
        ns = {'m': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}
        with ZipFile(BytesIO(wizard._xlsx(accounting=True))) as detailed:
            self.assertEqual(original, detailed.read('xl/worksheets/sheet1.xml'))
            strings = [''.join(s.itertext()) for s in ElementTree.fromstring(detailed.read('xl/sharedStrings.xml'))]
            detail = ElementTree.fromstring(detailed.read('xl/worksheets/sheet2.xml'))
            summary = ElementTree.fromstring(detailed.read('xl/worksheets/sheet3.xml'))
            reconciliation = ElementTree.fromstring(detailed.read('xl/worksheets/sheet4.xml'))
            workbook = ElementTree.fromstring(detailed.read('xl/workbook.xml'))
            self.assertEqual([sheet.get('name') for sheet in workbook.findall('m:sheets/m:sheet', ns)][1:],
                             ['Detalle contable', 'Por cuenta', 'Cuadratura'])

        def value(sheet, address):
            cell = sheet.find(".//m:c[@r='%s']" % address, ns)
            raw = cell.find('m:v', ns).text
            return strings[int(raw)] if cell.get('t') == 's' else float(raw)

        accounts = {}
        row = 6
        for index, move in enumerate(moves, 1):
            lines = move.line_ids.filtered('account_id')
            for line in lines:
                code = line.account_id.code
                self.assertEqual(value(detail, f'A{row}'), index)
                self.assertEqual(value(detail, f'H{row}'), move.name)
                self.assertEqual(value(detail, f'I{row}'), code)
                totals = accounts.setdefault(code, [0.0, 0.0, 0.0])
                for i, column in enumerate('LMN'):
                    amount = (line.debit, line.credit, line.balance)[i]
                    self.assertEqual(value(detail, f'{column}{row}'), amount)
                    totals[i] += amount
                row += 1

            def document_cell(column, number=index + 5):
                return value(reconciliation, f'{column}{number}')

            self.assertEqual(document_cell('A'), index)
            self.assertEqual(document_cell('B'), (move.date - date(1899, 12, 30)).days)
            self.assertEqual(document_cell('C'), (move.invoice_date - date(1899, 12, 30)).days)
            self.assertEqual(document_cell('D'), move.l10n_latam_document_number or move.ref or move.name)
            self.assertEqual(document_cell('E'), move.partner_id.name)
            self.assertEqual(document_cell('F'), move.name)
            self.assertEqual(document_cell('G'), move.company_id.name)
            if wizard.book == 'sales':
                self.assertEqual(document_cell('H'), move.invoice_user_id.name)
            self.assertCountEqual([code.strip() for code in document_cell('I').split(',')],
                                  lines.account_id.mapped('code'))
            self.assertEqual(tuple(document_cell(col) for col in 'JKLM'), expected_amounts[index - 1])
            self.assertEqual(document_cell('N'), sum(lines.mapped('debit')))
            self.assertEqual(document_cell('O'), sum(lines.mapped('credit')))
            self.assertEqual(document_cell('P'), 0)
        self.assertEqual(value(detail, f'N{row}'), 0)
        for row, code in enumerate(sorted(accounts), 6):
            self.assertEqual(value(summary, f'A{row}'), code)
            self.assertEqual([value(summary, f'{col}{row}') for col in 'DEF'], accounts[code])
        self.assertIn('-detalle-contable.xlsx', wizard.action_download_accounting()['url'])

    def test_empty_and_restricted_accounting_download(self):
        wizard = self.book('purchases')
        with ZipFile(BytesIO(wizard._xlsx(accounting=True))) as empty:
            self.assertIn(b'Sin movimientos', empty.read('xl/sharedStrings.xml'))
            for number in (2, 3, 4):
                sheet = empty.read(f'xl/worksheets/sheet{number}.xml')
                self.assertNotIn(b'SUBTOTAL', sheet)
        fees = self.book('fees')
        with self.assertRaises(UserError):
            fees.action_download_accounting()
        with self.assertRaises(UserError):
            fees.action_open_accounting()
        billing = new_test_user(self.env, login='steps_books_invoicing', groups='account.group_account_invoice',
                                company_id=self.env.company.id)
        for kind in ('sales', 'purchases'):
            standard = self.env['step.account.monthly.book'].with_user(billing).create({
                'book': kind, 'month': '12', 'year': 2026,
            })
            self.assertEqual(standard.action_download()['target'], 'download')
            with self.assertRaises(AccessError):
                standard.action_download_accounting()
            with self.assertRaises(AccessError):
                standard.action_open_accounting()

    def test_period_uses_posting_date_for_purchases_and_fees(self):
        september = date(2026, 9, 30)
        october = date(2026, 10, 1)
        november = date(2026, 11, 1)
        empty = self.env['account.tax']

        for book, document in (('purchases', 'dc_y_f_dte'), ('fees', 'dc_m_d_dtn')):
            with self.subTest(book=book):
                brought_forward = self.invoice('in_invoice', document, [(10000, empty)],
                                               day=september, accounting_day=october)
                deferred = self.invoice('in_invoice', document, [(20000, empty)],
                                        day=october, accounting_day=november)
                self.assertEqual((brought_forward.invoice_date, brought_forward.date), (september, october))
                self.assertEqual((deferred.invoice_date, deferred.date), (october, november))
                october_book = self.book(book)
                self.assertEqual(october_book._moves(), brought_forward)
                self.assertEqual(october_book._row(1, brought_forward)[7 if book == 'purchases' else 5], september)
                october_book.month = '11'
                self.assertEqual(october_book._moves(), deferred)

        sales = self.book('sales')
        sale = self.invoice('out_invoice', 'dc_a_f_dte', [(10000, empty)],
                            day=october, accounting_day=november)
        self.assertEqual((sale.invoice_date, sale.date), (october, november))
        self.assertEqual(sales._moves(), sale)
