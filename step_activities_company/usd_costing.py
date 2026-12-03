from datetime import timedelta

from odoo import api, fields, models


class ActivityUSDCost(models.Model):
    _inherit = 'step.tarja'

    activity_currency_id = fields.Many2one(related='company_id.currency_id')
    activity_usd_id = fields.Many2one('res.currency', compute='_compute_activity_usd_cost')
    activity_cost_base = fields.Monetary(
        'Costo en moneda de la empresa', currency_field='activity_currency_id',
        compute='_compute_activity_usd_cost',
    )
    activity_usd_rate_date = fields.Date(
        'Fecha de la cotización', compute='_compute_activity_usd_cost',
    )
    activity_usd_rate = fields.Float(
        'Moneda de la empresa por US$ 1', digits=(18, 6), compute='_compute_activity_usd_cost',
    )
    activity_cost_usd = fields.Monetary(
        'Costo en US$', currency_field='activity_usd_id', compute='_compute_activity_usd_cost',
    )

    @api.model
    def _activity_usd_quote(self, company, day, usd):
        source = company.currency_id
        if source == usd:
            return day, 1.0
        # Use the same six-day holiday lookback as the native harvest costing.
        quotation = self.env['res.currency.rate'].sudo().search([
            ('currency_id', '=', usd.id), ('name', '<=', day),
            ('name', '>=', day - timedelta(days=6)),
            ('company_id', 'in', [False, company.root_id.id]), ('rate', '>', 0),
        ], order='name desc, company_id.id, id desc', limit=1)
        if not quotation:
            return False, 0.0
        source_rate = source._get_rates(company.root_id, day)[source.id]
        return quotation.name, quotation.rate / source_rate

    @api.depends(
        'date', 'company_id.root_id', 'company_id.currency_id.rounding', 'tarja_type',
        'tarja_line.cost_empresa', 'tarja_cost_line.trato_total',
    )
    def _compute_activity_usd_cost(self):
        usd = self.env.ref('base.USD')
        quotations = {}
        for activity in self:
            currency = activity.activity_currency_id
            cost = (sum(activity.tarja_line.mapped('cost_empresa')) if activity.tarja_type == 'propio'
                    else sum(activity.tarja_cost_line.mapped('trato_total')))
            base = currency.round(cost) if currency else 0.0
            effective_date, conversion = False, 0.0
            if activity.date and currency:
                company = activity.company_id
                key = (company.root_id, currency, activity.date)
                if key not in quotations:
                    quotations[key] = activity._activity_usd_quote(company, activity.date, usd)
                effective_date, conversion = quotations[key]
            activity.activity_usd_id = usd
            activity.activity_cost_base = base
            activity.activity_usd_rate_date = effective_date
            activity.activity_usd_rate = 1 / conversion if conversion else 0.0
            activity.activity_cost_usd = usd.round(base * conversion)
