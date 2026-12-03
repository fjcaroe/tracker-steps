from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError


class HarvestActivity(models.Model):
    _inherit = 'step.tarja'

    step_is_harvest_activity = fields.Boolean('OT Cosecha?', copy=False)
    step_harvest_registry_id = fields.Many2one(
        'step.cosecha.registry', string='OT de cosecha', index=True,
        check_company=True, ondelete='restrict', copy=False,
    )

    @api.onchange('step_is_harvest_activity', 'company_id')
    def _onchange_step_harvest_activity(self):
        if not self.step_is_harvest_activity or self.step_harvest_registry_id.company_id != self.company_id:
            self.step_harvest_registry_id = False

    @api.constrains('step_is_harvest_activity', 'step_harvest_registry_id', 'company_id')
    def _check_step_harvest_activity(self):
        for activity in self:
            order = activity.step_harvest_registry_id
            if activity.step_is_harvest_activity and not order:
                raise ValidationError(_('Seleccione la OT de cosecha para imputar esta actividad.'))
            if order:
                if not activity.step_is_harvest_activity:
                    raise ValidationError(_('Marque OT Cosecha? para imputar esta actividad.'))
                if order.sudo().company_id != activity.company_id:
                    raise ValidationError(_('Seleccione una OT de cosecha de la empresa de la actividad.'))
                order.check_access('read')

    def write(self, values):
        if {'step_harvest_registry_id', 'step_is_harvest_activity', 'company_id'}.intersection(values):
            for activity in self.filtered(lambda record: (record.invoice_id or record.state == 'conta')
                                          and (record.step_is_harvest_activity or values.get('step_is_harvest_activity')
                                               or values.get('step_harvest_registry_id'))):
                if (values.get('step_harvest_registry_id', activity.step_harvest_registry_id.id) != activity.step_harvest_registry_id.id
                        or values.get('step_is_harvest_activity', activity.step_is_harvest_activity) != activity.step_is_harvest_activity
                        or values.get('company_id', activity.company_id.id) != activity.company_id.id):
                    raise UserError(_('El registro de actividades ya está contabilizado.'))
        return super().write(values)


class HarvestActivityCost(models.Model):
    _inherit = 'step.cosecha.registry'

    harvest_activity_ids = fields.One2many('step.tarja', 'step_harvest_registry_id', string='Actividades vinculadas')
    harvest_activity_cost = fields.Monetary(
        'Costo de actividades vinculadas', currency_field='harvest_company_currency_id',
        compute='_compute_harvest_activity_cost', store=True, aggregator=None,
    )

    @api.constrains('company_id')
    def _check_harvest_activity_company(self):
        for order in self:
            if order.sudo().harvest_activity_ids.company_id - order.company_id:
                raise ValidationError(_('La OT tiene actividades vinculadas a su empresa original.'))

    @api.depends('harvest_activity_ids.state', 'harvest_activity_ids.tarja_type',
                 'harvest_activity_ids.tarja_line.cost_empresa', 'harvest_activity_ids.tarja_cost_line.trato_total',
                 'company_id.currency_id.rounding')
    def _compute_harvest_activity_cost(self):
        for order in self:
            ready = order.harvest_activity_ids.filtered(lambda activity: activity.state in ('costo', 'conta'))
            own = ready.filtered(lambda activity: activity.tarja_type == 'propio')
            contractor = ready.filtered(lambda activity: activity.tarja_type == 'contratista')
            order.harvest_activity_cost = order.company_id.currency_id.round(
                sum(own.tarja_line.mapped('cost_empresa')) + sum(contractor.tarja_cost_line.mapped('trato_total'))
            ) if order.company_id else 0.0
