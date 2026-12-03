"""Harvest worksheet costs expressed in US dollars."""
from datetime import timedelta, timezone
from zoneinfo import ZoneInfo

from odoo import api, fields, models
from odoo.osv import expression


HARVEST_TIMEZONE = ZoneInfo('America/Santiago')
USD_COST_FIELDS = ('harvest_usd_rate_date', 'harvest_usd_rate', 'harvest_cost_usd')


class HarvestUSDCost(models.Model):
    _inherit = 'step.cosecha.registry'

    harvest_company_currency_id = fields.Many2one(related='company_id.currency_id')
    harvest_usd_id = fields.Many2one('res.currency', compute='_compute_harvest_usd_id')
    harvest_cost_base = fields.Monetary(
        'Costo en moneda de la empresa', currency_field='harvest_company_currency_id',
        compute='_compute_harvest_cost_base', store=True, aggregator=None,
    )
    harvest_usd_rate_date = fields.Date(
        'Fecha de la cotización', compute='_compute_harvest_cost_usd', store=True,
    )
    harvest_usd_rate = fields.Float(
        'Moneda de la empresa por US$ 1', digits=(18, 6),
        compute='_compute_harvest_cost_usd', store=True, aggregator=None,
    )
    harvest_cost_usd = fields.Monetary(
        'Valores en US$', currency_field='harvest_usd_id',
        compute='_compute_harvest_cost_usd', store=True, aggregator='sum',
    )

    def _compute_harvest_usd_id(self):
        self.harvest_usd_id = self.env.ref('base.USD')

    @api.depends(
        'type_tarea', 'company_id.currency_id.rounding', 'harvest_activity_cost', 'harvest_machinery_cost',
        'registry_line.cost_empresa', 'registry_tarja_line.harvest_total_cost',
        'registry_line.contract_id.sueldo_base',
        'registry_line.contract_id.resource_calendar_id.attendance_ids.hour_from',
        'registry_line.contract_id.resource_calendar_id.attendance_ids.hour_to',
        'registry_line.contract_id.resource_calendar_id.attendance_ids.dayofweek',
        'registry_line.contract_id.resource_calendar_id.attendance_ids.day_period',
        'company_id.sema_corrida_legal', 'company_id.sema_corrida',
        'company_id.gratificacion_legal', 'company_id.gratifica',
        'company_id.step_seguro', 'company_id.step_feriado', 'company_id.step_ias',
    )
    def _compute_harvest_cost_base(self):
        for order in self:
            lines, cost_field = order._harvest_worksheet_cost_lines()
            order.harvest_cost_base = order.company_id.currency_id.round(
                sum(lines.mapped(cost_field)) + order.harvest_activity_cost + order.harvest_machinery_cost
            ) if order.company_id else 0.0

    def _harvest_worksheet_cost_lines(self):
        self.ensure_one()
        if self.type_tarea == 'propio':
            return self.registry_line, 'cost_empresa'
        return self.registry_tarja_line, 'harvest_total_cost'

    @api.model
    def _harvest_usd_quote(self, company, day, usd):
        source = company.currency_id
        if source == usd:
            return day, 1.0
        # Match the official provider's holiday lookback. Months-old or future
        # rates would misstate the USD value of orders in gaps in the rate table.
        quotation = self.env['res.currency.rate'].search([
            ('currency_id', '=', usd.id), ('name', '<=', day),
            ('name', '>=', day - timedelta(days=6)),
            ('company_id', 'in', [False, company.root_id.id]),
        ], order='name desc, company_id.id, id desc', limit=1)
        if not quotation:
            return False, 0.0
        source_rate = source._get_rates(company.root_id, day)[source.id]
        conversion = quotation.rate / source_rate
        return quotation.name, conversion

    @api.depends(
        'date', 'company_id.currency_id', 'company_id.root_id', 'harvest_cost_base',
    )
    def _compute_harvest_cost_usd(self):
        usd = self.env.ref('base.USD')
        quotations = {}
        for order in self:
            effective_date, conversion = False, 0.0
            if order.date and order.company_id:
                day = order.date.replace(tzinfo=timezone.utc).astimezone(HARVEST_TIMEZONE).date()
                key = (order.company_id.root_id, order.company_id.currency_id, day)
                if key not in quotations:
                    quotations[key] = self._harvest_usd_quote(order.company_id, day, usd)
                effective_date, conversion = quotations[key]
            order.harvest_usd_rate_date = effective_date
            order.harvest_usd_rate = 1 / conversion if conversion else 0.0
            order.harvest_cost_usd = usd.round(order.harvest_cost_base * conversion)


class HarvestCurrencyRate(models.Model):
    _inherit = 'res.currency.rate'

    def _harvest_rate_keys(self):
        return {(row.currency_id.id, row.company_id.id, row.name) for row in self}

    def _refresh_harvest_usd(self, keys):
        usd = self.env.ref('base.USD')
        domains = []
        for currency, company, day in keys:
            # The local operation day begins after UTC midnight in Chile.
            domain = [('date', '>=', fields.Datetime.to_datetime(day))]
            if company:
                domain.append(('company_id', 'child_of', company))
            if currency != usd.id:
                domain.append(('company_id.currency_id', '=', currency))
            domains.append(domain)
        if domains:
            orders = self.env['step.cosecha.registry'].sudo().search(expression.OR(domains))
            for name in USD_COST_FIELDS:
                self.env.add_to_compute(orders._fields[name], orders)

    @api.model_create_multi
    def create(self, values):
        rates = super().create(values)
        rates._refresh_harvest_usd(rates._harvest_rate_keys())
        return rates

    def write(self, values):
        if not {'rate', 'company_rate', 'inverse_company_rate', 'name', 'currency_id', 'company_id'} & values.keys():
            return super().write(values)
        before = self._harvest_rate_keys()
        result = super().write(values)
        self._refresh_harvest_usd(before | self._harvest_rate_keys())
        return result

    def unlink(self):
        before = self._harvest_rate_keys()
        result = super().unlink()
        self._refresh_harvest_usd(before)
        return result
