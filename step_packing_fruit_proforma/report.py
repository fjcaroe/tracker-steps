"""Read immutable proforma annex rows without sending or creating documents."""
from odoo import api, models, _
from odoo.exceptions import UserError
from odoo.tools.misc import format_amount, formatLang


class FruitProformaReport(models.AbstractModel):
    _name = 'report.step_packing_fruit_proforma.report_fruit_proforma'
    _description = 'Proforma mensual de compra de fruta'

    @staticmethod
    def _guide_text(value):
        if isinstance(value, str):
            return value
        if not value:
            return ''
        if isinstance(value, (list, tuple)) and all(isinstance(item, str) for item in value):
            return ', '.join(value)
        raise UserError(_('El anexo de la proforma contiene una referencia de guía inválida.'))

    def _annex_rows(self, document, usd):
        rows = []
        for line in document.order_line.filtered(lambda item: not item.display_type):
            for source in line.step_fruit_source_rows or []:
                if not isinstance(source, dict):
                    raise UserError(_('El anexo de la proforma contiene una fila inválida.'))
                row = dict(source)
                row['receipt_guides'] = self._guide_text(row.get('receipt_guides'))
                row['usd_price'] = row.get('source_price') if row.get('source_currency_id') == usd.id else None
                rows.append(row)
        # Contract and older proformas may only refer to the native tarja.
        # Prefer the original caliber snapshot whenever the document has one.
        tags_without_snapshot = {row.get('tag_id') for row in rows if 'caliber_name' not in row}
        tag_ids = tags_without_snapshot.intersection(document.step_fruit_tag_ids.ids)
        if tag_ids and self.env['stock.quant.package'].has_access('read'):
            tags = self.env['stock.quant.package'].search([('id', 'in', list(tag_ids))])
            visible = self.env['step.management.fruit.caliber'].search([('id', 'in', tags.fruit_caliber_id.ids)])
            caliber_names = {caliber.id: caliber.display_name for caliber in visible}
            by_tag = {tag.id: caliber_names.get(tag.fruit_caliber_id.id) for tag in tags}
            for row in rows:
                row.setdefault('caliber_name', by_tag.get(row.get('tag_id')))
        return rows

    @api.model
    def _get_report_values(self, docids, data=None):
        docs = self.env['purchase.order'].browse(docids).exists()
        docs.check_access('read')
        if not docs or any(not doc.step_fruit_proforma for doc in docs):
            raise UserError(_('Este informe corresponde únicamente a proformas de compra de fruta.'))
        # Chilean fiscal references and Spanish labels use the same locale.
        language = 'es_CL' if self.env['res.lang'].search_count([('code', '=', 'es_CL'), ('active', '=', True)]) else self.env.lang
        localized = self.with_context(lang=language)
        docs = docs.with_context(lang=language)
        usd = self.env.ref('base.USD')
        clp = self.env.ref('base.CLP')
        annexes = {doc.id: localized._annex_rows(doc, usd) for doc in docs}
        pricing = {}
        for doc_id, rows in annexes.items():
            usd_rows = [row for row in rows if row['usd_price'] is not None]
            rates = {round(row['exchange_rate'], 8) for row in usd_rows if row.get('exchange_rate')}
            pricing[doc_id] = {
                'show_usd': bool(usd_rows),
                'exchange_rate': next(iter(rates)) if len(rates) == 1 else None,
            }

        def format_price(number):
            return formatLang(localized.env, number or 0, digits=12).rstrip('0').rstrip(',.')

        return {
            'doc_ids': docs.ids, 'doc_model': 'purchase.order', 'docs': docs,
            # The printout identifies the legal buyer even for branch-only
            # accountants. The template reads the identity, address and logo.
            'buyer_by_document': {doc.id: doc.company_id.root_id.sudo() for doc in docs},
            'annex_by_document': annexes,
            'pricing_by_document': pricing,
            'format_quantity': lambda number: formatLang(localized.env, number or 0, digits=4),
            'format_source_price': format_price,
            'format_unit_price': lambda number, currency: (
                formatLang(localized.env, number or 0, digits=2) if currency == clp else format_price(number)
            ),
            'format_money': lambda number, currency: format_amount(localized.env, number or 0, currency),
        }
