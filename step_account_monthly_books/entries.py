"""Additional, internal worksheets for the monthly purchase and sales books."""

from xlsxwriter.utility import xl_range

from odoo import _
from odoo.exceptions import UserError


DETAIL = (
    'Correlativo', 'Fecha contable', 'Fecha de factura', 'Tipo de Doc', 'Número de Documento',
    'RUT Nº', 'Proveedor', 'Asiento', 'Nº de cuenta', 'Nombre de cuenta', 'Glosa',
    'Debe', 'Haber', 'Saldo',
)
BY_ACCOUNT = ('Nº de cuenta', 'Nombre de cuenta', 'Apuntes', 'Debe', 'Haber', 'Saldo')


CHECKS = (
    'Correlativo', 'Fecha contable', 'Fecha de factura', 'Nº documento', 'Contacto', 'Asiento',
    'Empresa', 'Responsable', 'Cuentas imputadas', 'Neto afecto', 'Exento', 'IVA', 'Total',
    'Debe', 'Haber', 'Diferencia',
)


def _sheet(book, title, columns, widths, company, start, heading, sales):
    sheet = book.add_worksheet(title)
    sheet.merge_range(0, 0, 0, len(columns) - 1, title.upper(), heading)
    sheet.set_row(0, 24)
    sheet.write_row(1, 0, ('Empresa', company.name, 'RUT', company.vat or ''))
    sheet.write_row(2, 0, ('Mes de emisión' if sales else 'Mes contable', start.strftime('%m/%Y'), 'Moneda', company.currency_id.name))
    sheet.write_row(4, 0, columns, heading)
    sheet.set_row(4, 22)
    for col, width in enumerate(widths):
        sheet.set_column(col, col, width)
    sheet.freeze_panes(5, 2)
    sheet.set_landscape()
    sheet.fit_to_pages(1, 0)
    sheet.repeat_rows(0, 4)
    sheet.set_footer('&L&A&R&P / &N')
    return sheet


def _finish(sheet, row, columns, totals, currency, total_format):
    sheet.autofilter(4, 0, max(4, row - 1), len(columns) - 1)
    sheet.write(row, 0, 'Total visible' if row > 5 else 'Sin movimientos', total_format)
    for col, value in enumerate(totals, len(columns) - len(totals)):
        if row > 5:
            cell_range = xl_range(5, col, row - 1, col)
            sheet.write_formula(row, col, f'=SUBTOTAL(9,{cell_range})', total_format, currency.round(value))
        else:
            sheet.write_number(row, col, 0, total_format)


def write_entries(book, entries, moves, kind, company, start, heading, date_format, money, total):
    """Keep the original posted signs, including tax, payable and refund lines."""
    sales = kind == 'sales'
    columns = DETAIL[:6] + ('Cliente' if sales else 'Proveedor',) + DETAIL[7:]
    detail = _sheet(book, 'Detalle contable', columns,
                    (19, 32, 19, 19, 25, 19, 32, 25, 18, 34, 40, 18, 18, 18), company, start, heading, sales)
    accounts = {}
    totals = [0.0, 0.0, 0.0]
    row = 5
    for document, account, label, amounts in entries:
        if row >= 1048575:
            raise UserError(_('El detalle contable supera el límite de filas de una hoja de Excel.'))
        index, posting_date, invoice_date, *reference = document
        detail.write_number(row, 0, index)
        detail.write_datetime(row, 1, posting_date, date_format)
        if invoice_date:
            detail.write_datetime(row, 2, invoice_date, date_format)
        detail.write_row(row, 3, reference)
        detail.write_string(row, 8, account.code or '')
        detail.write_row(row, 9, (account.name, label))
        detail.write_row(row, 11, amounts, money)
        values = accounts.setdefault(account.id, [account.code or '', account.name, 0, 0.0, 0.0, 0.0])
        values[2] += 1
        for i, amount in enumerate(amounts):
            values[i + 3] += amount
            totals[i] += amount
        row += 1
    _finish(detail, row, DETAIL, totals, company.currency_id, total)

    summary = _sheet(book, 'Por cuenta', BY_ACCOUNT, (20, 45, 18, 22, 22, 22), company, start, heading, sales)
    row = 5
    for values in sorted(accounts.values(), key=lambda item: (item[0], item[1])):
        summary.write_string(row, 0, values[0])
        summary.write_row(row, 1, values[1:3])
        summary.write_row(row, 3, values[3:], money)
        row += 1
    _finish(summary, row, BY_ACCOUNT, totals, company.currency_id, total)

    # Document amounts appear once here, never repeated for each journal item.
    columns = list(CHECKS)
    columns[4] = 'Cliente' if sales else 'Proveedor'
    columns[7] = 'Vendedor' if sales else 'Compradores'
    columns[12] = 'Total a recibir' if sales else 'Total a pagar'
    checks = _sheet(book, 'Cuadratura', columns, (20, 32, 20, 22, 36, 23, 26, 32, 46) + (18,) * 7,
                    company, start, heading, sales)
    totals = [0.0] * 7
    for index, move in enumerate(moves, 1):
        row = 4 + index
        checks.write_number(row, 0, index)
        checks.write_datetime(row, 1, move.date, date_format)
        if move.invoice_date:
            checks.write_datetime(row, 2, move.invoice_date, date_format)
        users = move.invoice_user_id if sales else move.step_book_buyer_ids
        checks.write_row(row, 3, (
            move.l10n_latam_document_number or move.ref or move.name, move.partner_id.name or '',
            move.name, company.name, ', '.join(users.mapped('name')),
            ', '.join(sorted(filter(None, move.step_book_account_ids.mapped('code')))),
        ))
        amounts = (move.step_book_net, move.step_book_exempt, move.step_book_vat, move.step_book_total,
                   move.step_book_debit, move.step_book_credit, move.step_book_difference)
        checks.write_row(row, 9, amounts, money)
        for i, amount in enumerate(amounts):
            totals[i] += amount
    _finish(checks, 5 + len(moves), columns, totals, company.currency_id, total)
