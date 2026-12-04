from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError


ADDITIONAL_DESTINATIONS = ('step_activity_order_id', 'step_machinery_order_id', 'step_packing_order_id')
DESTINATIONS = ADDITIONAL_DESTINATIONS + (
    'bpa_order_id', 'step_harvest_registry_id', 'step_container_work_order_id',
)
COSTED_STATES = ('costed', 'accounted')


def received_cost(order, usages):
    return order.company_id.currency_id.round(sum(
        usage.total_cost for usage in usages
        if usage.company_id == order.company_id and usage.state in COSTED_STATES
    ))


class MachineryUsage(models.Model):
    _inherit = 'step.hrs.machinery'

    step_activity_order_id = fields.Many2one(
        'step.tarja', 'OT de actividades', copy=False, index=True, check_company=True, ondelete='restrict',
    )
    step_machinery_order_id = fields.Many2one(
        'step.hrs.machinery', 'OT de maquinaria', copy=False, index=True, check_company=True, ondelete='restrict',
    )
    step_packing_order_id = fields.Many2one(
        'step.packing.production', 'OT de Packing', copy=False, index=True, check_company=True, ondelete='restrict',
    )
    step_supporting_usage_ids = fields.One2many(
        'step.hrs.machinery', 'step_machinery_order_id', string='Horas máquina imputadas',
    )
    step_received_machinery_cost = fields.Monetary(
        'Costo de otras horas máquina', compute='_compute_received_machinery_cost',
    )

    @api.depends('step_supporting_usage_ids.state', 'step_supporting_usage_ids.total_cost',
                 'step_supporting_usage_ids.company_id', 'company_id')
    def _compute_received_machinery_cost(self):
        for order in self:
            order.step_received_machinery_cost = received_cost(order, order.step_supporting_usage_ids)

    @api.constrains(*DESTINATIONS, 'company_id')
    def _check_additional_order_cost_destination(self):
        for usage in self:
            additional = [usage[field] for field in ADDITIONAL_DESTINATIONS if usage[field]]
            if not additional:
                continue
            if sum(bool(usage[field]) for field in DESTINATIONS) != 1:
                raise ValidationError(_('Seleccione una sola OT para imputar estas horas máquina.'))
            order, = additional
            order.check_access('read')
            if order.company_id != usage.company_id:
                raise ValidationError(_('La OT debe pertenecer a la empresa del registro de horas.'))
        if self.sudo()._has_cycle('step_machinery_order_id'):
            raise ValidationError(_('La imputación entre órdenes de maquinaria no puede ser circular.'))

    def write(self, vals):
        edited = (set(ADDITIONAL_DESTINATIONS) | {'company_id'}) & vals.keys()
        for usage in self.filtered(lambda row: (row.invoice_id or row.state == 'accounted')):
            if edited and any(vals[field] != usage[field].id for field in edited) and (
                any(usage[field] for field in ADDITIONAL_DESTINATIONS)
                or any(vals.get(field) for field in ADDITIONAL_DESTINATIONS)
            ):
                raise UserError(_('El registro de horas de maquinaria ya está contabilizado.'))
        return super().write(vals)


class ActivityOrder(models.Model):
    _inherit = 'step.tarja'

    step_supporting_usage_ids = fields.One2many(
        'step.hrs.machinery', 'step_activity_order_id', string='Horas máquina imputadas',
    )
    step_machinery_currency_id = fields.Many2one(related='company_id.currency_id')
    step_received_machinery_cost = fields.Monetary(
        'Costo de horas máquina', currency_field='step_machinery_currency_id',
        compute='_compute_received_machinery_cost',
    )

    @api.depends('step_supporting_usage_ids.state', 'step_supporting_usage_ids.total_cost',
                 'step_supporting_usage_ids.company_id', 'company_id')
    def _compute_received_machinery_cost(self):
        for order in self:
            order.step_received_machinery_cost = received_cost(order, order.step_supporting_usage_ids)


class PackingOrder(models.Model):
    _inherit = 'step.packing.production'

    step_supporting_usage_ids = fields.One2many(
        'step.hrs.machinery', 'step_packing_order_id', string='Horas máquina imputadas',
    )
    step_machinery_currency_id = fields.Many2one(related='company_id.currency_id')
    step_received_machinery_cost = fields.Monetary(
        'Costo de horas máquina', currency_field='step_machinery_currency_id',
        compute='_compute_received_machinery_cost',
    )

    @api.depends('step_supporting_usage_ids.state', 'step_supporting_usage_ids.total_cost',
                 'step_supporting_usage_ids.company_id', 'company_id')
    def _compute_received_machinery_cost(self):
        for order in self:
            order.step_received_machinery_cost = received_cost(order, order.step_supporting_usage_ids)


class BpaOrder(models.Model):
    _inherit = 'step.agriculture.application'

    step_supporting_usage_ids = fields.One2many(
        'step.hrs.machinery', 'bpa_order_id', string='Horas máquina imputadas',
    )
    step_received_machinery_cost = fields.Monetary(
        'Costo de horas máquina vinculadas', compute='_compute_received_machinery_cost',
    )

    @api.depends('step_supporting_usage_ids.state', 'step_supporting_usage_ids.total_cost',
                 'step_supporting_usage_ids.company_id', 'company_id')
    def _compute_received_machinery_cost(self):
        for order in self:
            order.step_received_machinery_cost = received_cost(order, order.step_supporting_usage_ids)
