from odoo import _, api, fields, models
from odoo.exceptions import AccessError

ACCOUNTING_GROUPS = 'account.group_account_readonly,account.group_account_user'

# SII codes for IVA retenido, including the variants for total retention.
VAT_WITHHOLDING_CODES = {15, 30, 31, 32, 33, 34, 36, 37, 38, 39, 41, 46, 47, 48,
                        301, 321, 331, 341, 361, 371, 481}


def posted_amounts(move, *, fees=False):
    # Work from posted balances in company currency, including export invoices in another currency.
    sign = -1 if move.is_sale_document() else 1
    amounts = dict(exempt=0.0, net=0.0, vat=0.0, specific=0.0, withheld=0.0)
    for line in move.line_ids:
        tax = line.tax_line_id
        code = tax.l10n_cl_sii_code
        amount = sign * line.balance
        if tax:
            if code in VAT_WITHHOLDING_CODES and tax.amount < 0:
                amounts['withheld'] -= amount
            elif code == 14:
                amounts['vat'] += amount
            else:
                amounts['specific'] += amount
        elif line.display_type == 'product':
            tax_codes = line.tax_ids.flatten_taxes_hierarchy().mapped('l10n_cl_sii_code')
            taxable = 14 in tax_codes or (fees and 15 in tax_codes)
            amounts['net' if taxable else 'exempt'] += amount
    currency = move.company_currency_id
    payable = currency.round(-sign * move.amount_total_signed)
    withheld = currency.round(amounts['withheld'])
    amounts.update(
        payable=payable,
        gross=currency.round(payable + withheld),
        remaining_vat=currency.round(amounts['vat'] - withheld) if withheld else None,
    )
    return amounts


def check_accounting_access(env):
    if not any(env.user.has_group(group) for group in ACCOUNTING_GROUPS.split(',')):
        raise AccessError(_('Se requiere acceso de consulta contable para ver el detalle.'))
    for model in ('account.move', 'account.move.line', 'account.account'):
        env[model].check_access('read')


class AccountMove(models.Model):
    _inherit = 'account.move'

    # Read-only, non-stored values over the actual documents. No report tables.
    step_book_account_ids = fields.Many2many(
        'account.account', string='Cuentas imputadas', compute='_compute_book_totals', groups=ACCOUNTING_GROUPS)
    step_book_buyer_ids = fields.Many2many(
        'res.users', string='Compradores', compute='_compute_book_buyers', groups=ACCOUNTING_GROUPS)
    step_book_net = fields.Monetary(string='Neto afecto', compute='_compute_book_totals',
                                    currency_field='company_currency_id', groups=ACCOUNTING_GROUPS)
    step_book_exempt = fields.Monetary(string='Exento', compute='_compute_book_totals',
                                      currency_field='company_currency_id', groups=ACCOUNTING_GROUPS)
    step_book_vat = fields.Monetary(string='IVA', compute='_compute_book_totals',
                                   currency_field='company_currency_id', groups=ACCOUNTING_GROUPS)
    step_book_total = fields.Monetary(string='Total del documento', compute='_compute_book_totals',
                                     currency_field='company_currency_id', groups=ACCOUNTING_GROUPS)
    step_book_debit = fields.Monetary(string='Debe', compute='_compute_book_totals',
                                     currency_field='company_currency_id', groups=ACCOUNTING_GROUPS)
    step_book_credit = fields.Monetary(string='Haber', compute='_compute_book_totals',
                                      currency_field='company_currency_id', groups=ACCOUNTING_GROUPS)
    step_book_difference = fields.Monetary(string='Diferencia del asiento', compute='_compute_book_totals',
                                          currency_field='company_currency_id', groups=ACCOUNTING_GROUPS)

    @api.depends_context('uid', 'company')
    @api.depends('line_ids.balance', 'line_ids.debit', 'line_ids.credit', 'line_ids.account_id',
                 'line_ids.tax_line_id', 'line_ids.tax_ids', 'line_ids.display_type',
                 'amount_total_signed', 'move_type')
    def _compute_book_totals(self):
        for move in self:
            lines = move.line_ids.filtered('account_id')
            amounts = posted_amounts(move)
            move.step_book_account_ids = lines.account_id
            move.step_book_net = amounts['net']
            move.step_book_exempt = amounts['exempt']
            move.step_book_vat = amounts['vat']
            move.step_book_total = amounts['payable']
            move.step_book_debit = sum(lines.mapped('debit'))
            move.step_book_credit = sum(lines.mapped('credit'))
            move.step_book_difference = move.company_currency_id.round(move.step_book_debit - move.step_book_credit)

    @api.depends_context('uid', 'company')
    @api.depends('invoice_line_ids', 'move_type')
    def _compute_book_buyers(self):
        # Purchase is optional. A vendor bill can combine several orders.
        lines = self.env['account.move.line']
        users = self.env['res.users']
        for move in self:
            move.step_book_buyer_ids = users
        if 'purchase_line_id' not in lines._fields:
            return
        purchase_lines = self.env['purchase.order.line']
        orders = self.env['purchase.order']
        if not (purchase_lines.has_access('read') and orders.has_access('read')):
            return
        bills = self.filtered(lambda move: move.move_type in ('in_invoice', 'in_refund'))
        visible_lines = purchase_lines.search([('id', 'in', bills.invoice_line_ids.purchase_line_id.ids)])
        visible_orders = orders.search([('id', 'in', visible_lines.order_id.ids)])
        for move in bills:
            linked = (move.invoice_line_ids.purchase_line_id & visible_lines).order_id & visible_orders
            move.step_book_buyer_ids = linked.filtered(lambda order: order.company_id == move.company_id).user_id

    def action_step_book_entries(self):
        self.ensure_one()
        check_accounting_access(self.env)
        self.check_access('read')
        view = self.env.ref('step_account_monthly_books.view_book_entry_list')
        return {
            'type': 'ir.actions.act_window', 'name': _('Apuntes de %s', self.name),
            'res_model': 'account.move.line', 'views': [(view.id, 'list')],
            'domain': [('move_id', '=', self.id), ('account_id', '!=', False)],
            'context': {'create': False, 'edit': False, 'delete': False, 'import_enabled': False},
        }
