from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError


class HarvestMachineryUsage(models.Model):
    _inherit = 'step.hrs.machinery'

    step_harvest_registry_id = fields.Many2one(
        'step.cosecha.registry', string='OT de cosecha', index=True,
        check_company=True, ondelete='restrict', copy=False,
    )
    machinery_usd_id = fields.Many2one('res.currency', compute='_compute_machinery_cost_usd')
    machinery_usd_rate_date = fields.Date(
        'Fecha de la cotización', compute='_compute_machinery_cost_usd',
    )
    machinery_usd_rate = fields.Float(
        'Moneda de la empresa por US$ 1', digits=(18, 6), compute='_compute_machinery_cost_usd',
    )
    machinery_cost_usd = fields.Monetary(
        'Costo en US$', currency_field='machinery_usd_id', compute='_compute_machinery_cost_usd',
    )

    @api.constrains('step_harvest_registry_id', 'company_id')
    def _check_harvest_order(self):
        for usage in self.filtered('step_harvest_registry_id'):
            order = usage.step_harvest_registry_id
            if order.sudo().company_id != usage.company_id:
                raise ValidationError(_('Seleccione una OT de cosecha de la empresa del registro de horas.'))
            order.check_access('read')
        self._check_machinery_cost_destination()

    def _check_machinery_cost_destination(self):
        if 'step_container_work_order_id' in self._fields and any(
            usage.step_harvest_registry_id and usage.step_container_work_order_id for usage in self
        ):
            raise ValidationError(_('Seleccione una OT de cosecha o una OT de envases para el mismo registro.'))

    def write(self, values):
        if 'step_harvest_registry_id' in values or 'company_id' in values:
            for usage in self.filtered(lambda item: item.invoice_id or item.state == 'accounted'):
                old_order = usage.step_harvest_registry_id.id
                new_order = values.get('step_harvest_registry_id', old_order)
                if new_order != old_order or (
                    old_order and values.get('company_id', usage.company_id.id) != usage.company_id.id
                ):
                    raise UserError(_('El registro de horas de maquinaria ya está contabilizado.'))
        result = super().write(values)
        if 'step_container_work_order_id' in values:
            self._check_machinery_cost_destination()
        return result

    @api.depends('total_cost', 'date', 'company_id.currency_id', 'company_id.root_id')
    def _compute_machinery_cost_usd(self):
        harvest = self.env['step.cosecha.registry'].sudo()
        usd = self.env.ref('base.USD')
        quotations = {}
        for usage in self:
            effective_date, conversion = False, 0.0
            if usage.date and usage.company_id:
                company = usage.company_id
                key = (company.root_id, company.currency_id, usage.date)
                if key not in quotations:
                    quotations[key] = harvest._harvest_usd_quote(company, usage.date, usd)
                effective_date, conversion = quotations[key]
            usage.machinery_usd_id = usd
            usage.machinery_usd_rate_date = effective_date
            usage.machinery_usd_rate = 1 / conversion if conversion else 0.0
            usage.machinery_cost_usd = usd.round(usage.total_cost * conversion)


class HarvestMachineryCost(models.Model):
    _inherit = 'step.cosecha.registry'

    harvest_machinery_ids = fields.One2many(
        'step.hrs.machinery', 'step_harvest_registry_id', string='Horas máquina vinculadas',
    )
    harvest_machinery_cost = fields.Monetary(
        'Costo de maquinaria vinculada', currency_field='harvest_company_currency_id',
        compute='_compute_harvest_machinery_cost', store=True, aggregator=None,
    )

    @api.constrains('company_id')
    def _check_harvest_machinery_company(self):
        for order in self:
            if order.sudo().harvest_machinery_ids.company_id - order.company_id:
                raise ValidationError(_('La OT tiene registros de maquinaria vinculados a su empresa original.'))

    @api.depends('harvest_machinery_ids.state', 'harvest_machinery_ids.total_cost',
                 'company_id.currency_id.rounding')
    def _compute_harvest_machinery_cost(self):
        for order in self:
            usages = order.harvest_machinery_ids.filtered(lambda usage: usage.state in ('costed', 'accounted'))
            currency = order.harvest_company_currency_id
            order.harvest_machinery_cost = currency.round(sum(usages.mapped('total_cost'))) if currency else 0.0
