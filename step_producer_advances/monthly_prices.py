"""Price native monthly Packing proformas from producer lists by caliber."""
from collections import defaultdict

from odoo import Command, api, fields, models, _
from odoo.exceptions import UserError, ValidationError
from odoo.tools.float_utils import float_round

from .claims import RECEIPT_BASES, lock_companies, source_key
from .pricelist import producer_bill_product


class MonthlyPackingPrices(models.TransientModel):
    _inherit = 'step.packing.monthly.fruit.bill'

    step_monthly_pricing = fields.Selection([
        ('contract', 'Contrato'), ('pricelist', 'Lista de precios'),
    ], string='Precio según', required=True, default='contract')
    step_monthly_pricelist_id = fields.Many2one('product.pricelist', string='Lista de precios')
    step_monthly_price_date = fields.Date(string='Fecha de proforma', default=fields.Date.context_today)
    step_monthly_excluded_product_ids = fields.Many2many(
        'product.product', 'step_monthly_bill_excluded_product_rel',
        string='Productos excluidos',
        domain="""[
            '|', ('categ_id.name', '=ilike', 'fruta'), ('categ_id.name', '=ilike', '1 fruta'),
            '|', ('company_id', '=', False), ('company_id', 'parent_of', company_id)
        ]""",
        help='Omite los productos seleccionados antes de buscar sus precios. La exclusión se aplica a esta preparación.',
    )

    @api.onchange('step_monthly_basis')
    def _onchange_monthly_basis(self):
        if self.step_monthly_basis in RECEIPT_BASES:
            self.step_monthly_pricing = 'pricelist'
            self.contract_id = False

    @api.onchange('step_monthly_pricing')
    def _onchange_monthly_pricing(self):
        if self.step_monthly_pricing == 'pricelist':
            self.contract_id = False
        else:
            self.step_monthly_pricelist_id = False

    def _fruit_prepare_documents(self, ignore_legacy=False, only_orders=None, reuse_draft=True):
        self.ensure_one()
        excluded = self.step_monthly_excluded_product_ids
        if excluded:
            excluded.check_access('read')
            if excluded - excluded.filtered_domain([
                '|', ('categ_id.name', '=ilike', 'fruta'), ('categ_id.name', '=ilike', '1 fruta'),
                '|', ('company_id', '=', False), ('company_id', 'parent_of', self.company_id.id),
            ]):
                raise ValidationError(_('Seleccione productos de la categoría de fruta disponibles para la compañía.'))
        if self.step_monthly_pricing != 'pricelist':
            if self.step_monthly_basis in RECEIPT_BASES:
                raise ValidationError(_('Seleccione una lista de precios para calcular sobre recepciones.'))
            return super()._fruit_prepare_documents(ignore_legacy, only_orders, reuse_draft)
        if not self.env.user.has_group('account.group_account_user') or self.company_id not in self.env.companies:
            raise UserError(_('La preparación mensual requiere acceso a Contabilidad y a la empresa seleccionada.'))
        if self.contract_id:
            raise ValidationError(_('Quite el contrato al preparar la proforma con una lista de precios.'))
        prices = self.step_monthly_pricelist_id
        prices.check_access('read')
        currencies = self.env.ref('base.CLP') | self.env.ref('base.USD')
        if (not prices.step_advance_price or not prices.active or prices.currency_id not in currencies
                or not prices.especie_id or self.company_id not in prices.step_advance_company_ids
                or not self.step_monthly_price_date):
            raise ValidationError(_('Seleccione una lista de productores en CLP o USD para la especie y compañía, y la fecha de proforma.'))
        lock_companies(self.company_id)
        prices.flush_recordset()
        self.env.cr.execute('SELECT id FROM product_pricelist WHERE id=%s FOR SHARE', [prices.id])
        if prices.item_ids:
            self.env.cr.execute('SELECT id FROM product_pricelist_item WHERE id=ANY(%s) ORDER BY id FOR SHARE',
                                [prices.item_ids.ids])
        rate = float_round(prices._advance_exchange_rate(self.company_id, self.step_monthly_price_date),
                           precision_digits=12)
        if rate <= 0:
            raise ValidationError(_('El tipo de cambio de la moneda de la lista debe ser positivo.'))
        scoped = self.with_company(self.company_id).with_context(_monthly_pricing_rate=rate)
        if self.step_monthly_basis in RECEIPT_BASES:
            if ignore_legacy or only_orders is not None:
                raise ValidationError(_('La preparación desde recepciones se inicia desde el asistente mensual.'))
            return scoped._prepare_monthly_receipts(reuse_draft)
        return super(MonthlyPackingPrices, scoped)._fruit_prepare_documents(ignore_legacy, only_orders, reuse_draft)

    def _prepare_monthly_receipts(self, reuse_draft):
        self.ensure_one()
        if self.date_end < self.date_start or self.date_start.strftime('%Y-%m') != self.date_end.strftime('%Y-%m'):
            raise ValidationError(_('Seleccione un período válido dentro del mismo mes.'))
        prices = self.step_monthly_pricelist_id
        reader = self.env['step.producer.advance.prepare'].create({
            'company_id': self.company_id.id, 'basis': self.step_monthly_basis,
            'date_from': self.date_start, 'date_to': self.date_end,
            'producer_ids': [Command.set(self.producer_ids.ids)],
            'species_ids': [Command.set(prices.especie_id.ids)],
            'pricelist_id': prices.id, 'proforma_date': self.step_monthly_price_date,
            'net_due': self.step_monthly_price_date, 'vat_due': self.step_monthly_price_date,
        })
        source_rows = reader._source_rows()
        if self.step_monthly_excluded_product_ids:
            tags = self.env['stock.quant.package'].browse(sorted({row['tag_id'] for row in source_rows}))
            selected_ids = set(self._monthly_keep_tags(tags).ids)
            source_rows = [row for row in source_rows if row['tag_id'] in selected_ids]
        tags = self.env['stock.quant.package'].browse(sorted({row['tag_id'] for row in source_rows}))
        if tags:
            tags.check_access('write')
            self.env.cr.execute('SELECT id FROM stock_quant_package WHERE id=ANY(%s) ORDER BY id FOR UPDATE', [tags.ids])
            tags.invalidate_recordset(['step_fruit_proforma_id'])
        purchases = self.env['purchase.order']
        inputs = tags.filtered(lambda tag: tag.step_tag_kind == 'C')
        purchases._monthly_check_processed_claims(self.company_id, inputs)
        purchases._monthly_check_advance_claims(
            self.company_id, tags | purchases._monthly_processed_tags(self.company_id, inputs).with_env(tags.env),
            inputs, self.step_monthly_accept_unbilled_advances,
        )
        existing = tags.step_fruit_proforma_id.filtered(lambda quote: quote.step_fruit_state != 'cancel')
        matching = self._fruit_monthly_existing(existing)
        if existing - matching:
            raise UserError(_('La fruta ya pertenece a una compra mensual con otra base o lista de precios.'))
        matching.filtered(lambda quote: quote.step_fruit_state == 'draft').action_fruit_refresh_taxes()
        fresh_tags = tags - existing.step_fruit_tag_ids
        fresh_ids = set(fresh_tags.ids)
        fresh = [row for row in source_rows if row['tag_id'] in fresh_ids]
        if len({source_key(row) for row in fresh}) != len(fresh):
            raise ValidationError(_('La fuente de una tarja aparece en más de una recepción.'))
        rate = self.env.context['_monthly_pricing_rate']
        currency = self.company_id.currency_id
        groups = defaultdict(list)
        priced = reader._price_rows(fresh) if fresh else []
        reader.unlink()
        for row in priced:
            row.update(species_name=prices.especie_id.display_name,
                       pricelist_id=prices.id, source_currency_id=prices.currency_id.id,
                       exchange_rate=rate, price_unit=row['source_price'] * rate,
                       amount=row['source_amount'] * rate)
            groups[(row['producer_id'], row['species_id'], currency.id, row['dte'], row['retention_id'])].append(row)
        result = self._fruit_prepare_groups(groups, matching, reuse_draft)
        if not result:
            raise UserError(_('No hay fruta recibida pendiente de proforma para el período.'))
        return result._fruit_action()

    def _fruit_monthly_source_domain(self):
        domain = super()._fruit_monthly_source_domain()
        if self.step_monthly_pricing == 'pricelist':
            return domain + [('fruit_species_id', '=', self.step_monthly_pricelist_id.especie_id.id)]
        return domain

    def _monthly_keep_tags(self, tags):
        excluded = self.step_monthly_excluded_product_ids
        if not excluded:
            return tags
        omitted = self.env['stock.quant.package']
        for tag in tags:
            products = tag.step_tag_line_ids.product_id
            if not products & excluded:
                continue
            if products - excluded:
                raise ValidationError(_(
                    'La tarja %s contiene productos incluidos y excluidos. Seleccione sus productos juntos para conservar la trazabilidad.',
                    tag.display_name,
                ))
            omitted |= tag
        return tags - omitted

    def _fruit_monthly_tags(self, tags):
        return self._monthly_keep_tags(super()._fruit_monthly_tags(tags))

    def _fruit_monthly_draft(self, domain):
        if not self.step_monthly_excluded_product_ids:
            return super()._fruit_monthly_draft(domain)
        return self.env['purchase.order'].search(domain).filtered(
            lambda quote: not (quote.step_fruit_tag_ids.step_tag_line_ids.product_id
                               & self.step_monthly_excluded_product_ids))[:1]

    def _fruit_monthly_existing(self, quotes):
        quotes = super()._fruit_monthly_existing(quotes).filtered(
            lambda order: (order.step_monthly_basis or 'processed') == self.step_monthly_basis)
        if quotes.step_fruit_tag_ids.step_tag_line_ids.product_id & self.step_monthly_excluded_product_ids:
            raise UserError(_('La selección coincide con una proforma que contiene productos excluidos. Revise esa proforma antes de continuar.'))
        if self.step_monthly_pricing == 'pricelist':
            return quotes.filtered(lambda quote: quote.step_monthly_pricelist_id == self.step_monthly_pricelist_id)
        return quotes.filtered(lambda quote: not quote.step_monthly_pricelist_id)

    def _fruit_monthly_draft_domain(self):
        domain = super()._fruit_monthly_draft_domain()
        if self.step_monthly_pricing != 'pricelist':
            return domain + [('step_monthly_pricelist_id', '=', False)]
        return domain + [('step_monthly_pricelist_id', '=', self.step_monthly_pricelist_id.id),
                         ('date_order', '=', fields.Datetime.to_datetime(self.step_monthly_price_date)),
                         ('step_monthly_exchange_rate', '=', self.env.context['_monthly_pricing_rate'])]

    def _fruit_monthly_draft_values(self):
        if self.step_monthly_pricing != 'pricelist':
            return super()._fruit_monthly_draft_values()
        return dict(super()._fruit_monthly_draft_values(),
                    step_monthly_pricelist_id=self.step_monthly_pricelist_id.id,
                    step_monthly_exchange_rate=self.env.context['_monthly_pricing_rate'],
                    date_order=fields.Datetime.to_datetime(self.step_monthly_price_date))

    def _fruit_monthly_prices(self, production, tags):
        if self.step_monthly_pricing != 'pricelist':
            return super()._fruit_monthly_prices(production, tags)
        kg = self.env.ref('uom.product_uom_kgm')
        prices = self.step_monthly_pricelist_id
        rate = self.env.context['_monthly_pricing_rate']
        rows = []
        for tag in production.step_packing_output_tag_ids & tags:
            if tag.step_fruit_proforma_id and tag.step_fruit_proforma_id.step_fruit_state != 'cancel':
                continue
            if (tag.especie_id != prices.especie_id or not tag.fruit_caliber_id or not tag.step_tag_line_ids
                    or tag.step_tag_state in ('created', 'void')):
                raise UserError(_('OT %(order)s, tarja %(tag)s: revise la especie, el calibre y el estado de la tarja.',
                                  order=production.name, tag=tag.name))
            for detail in tag.step_tag_line_ids:
                if detail.producer_id != production.fruit_grower_id or detail.kilos <= 0:
                    raise UserError(_('OT %(order)s, tarja %(tag)s: revise el productor y los kilos de la tarja.',
                                      order=production.name, tag=tag.name))
                product = detail.product_id.with_company(self.company_id)
                try:
                    price, rule = prices.with_context(advance_variety_group=tag.variedad_id.grupo_variedad_id.id)._advance_price(
                        product, tag.step_advance_market_id, tag.step_packaging_id, detail.kilos, production.date,
                        tag.especie_id, caliber=tag.fruit_caliber_id)
                except UserError as error:
                    raise UserError(_('OT %(order)s, tarja %(tag)s. %(reason)s',
                                      order=production.name, tag=tag.name, reason=str(error))) from error
                billed, account = producer_bill_product(product, self.company_id)
                converted = price * rate
                rows.append({
                    'tag_id': tag.id, 'tag_line_id': detail.id, 'product_id': billed.id, 'uom_id': kg.id,
                    'quantity': detail.kilos, 'price_unit': converted, 'amount': converted * detail.kilos,
                    'expense_id': account.id, 'caliber_id': tag.fruit_caliber_id.id,
                    'caliber_name': tag.fruit_caliber_id.display_name, 'priced_product_id': product.id,
                    'price_rule_id': rule.id, 'pricelist_id': prices.id, 'source_currency_id': prices.currency_id.id,
                    'source_price': price, 'source_amount': price * detail.kilos, 'exchange_rate': rate,
                })
        return self.company_id.currency_id, rows
