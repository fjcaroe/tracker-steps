"""Optional native OP relations; no stock, accounting or operational documents are generated."""
from odoo import api, fields, models, _
from odoo.exceptions import ValidationError


class WeeklyOperation(models.AbstractModel):
    _name = 'step.weekly.operation.mixin'
    _description = 'Vínculo con la OP semanal'

    weekly_op_id = fields.Many2one('step.management.production.order', string='OP semanal',
        check_company=True, ondelete='restrict', copy=False, index=True,
        domain="[('company_id', '=', company_id), ('budget_id', '!=', False), ('state', '=', 'authorized'), ('iso_year', '=', weekly_op_year), ('iso_week', '=', weekly_op_week)]")
    weekly_op_year = fields.Integer(compute='_compute_weekly_op_calendar')
    weekly_op_week = fields.Integer(compute='_compute_weekly_op_calendar')

    def _weekly_operation_date(self):
        self.ensure_one()
        value = self[self._weekly_date_field]
        if self._fields[self._weekly_date_field].type == 'datetime' and value:
            return fields.Datetime.context_timestamp(self.with_context(tz=self.company_id.partner_id.tz or 'America/Santiago'), value).date()
        return value

    def _compute_weekly_op_calendar(self):
        for record in self:
            day = record._weekly_operation_date()
            record.weekly_op_year = day.isocalendar().year if day else 0
            record.weekly_op_week = day.isocalendar().week if day else 0

    def _validate_weekly_op(self):
        for record in self.filtered('weekly_op_id'):
            order = record.weekly_op_id
            order.check_access('read')
            day = record._weekly_operation_date()
            if not order.budget_id or order.company_id != record.company_id:
                raise ValidationError(_('La OP semanal debe pertenecer a la empresa del documento.'))
            if not day or (day.isocalendar().year, day.isocalendar().week) != (order.iso_year, order.iso_week):
                raise ValidationError(_('La fecha del documento debe corresponder a la semana de la OP.'))
            if order.state != 'authorized':
                raise ValidationError(_('Seleccione una OP semanal vigente y autorizada.'))

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        records._validate_weekly_op()
        return records

    def write(self, vals):
        result = super().write(vals)
        if {'weekly_op_id', 'company_id', self._weekly_date_field} & vals.keys():
            self._validate_weekly_op()
        return result


class Activities(models.Model):
    _name = 'step.tarja'
    _inherit = ['step.tarja', 'step.weekly.operation.mixin']
    _weekly_date_field = 'date'

    @api.depends('date', 'company_id')
    def _compute_weekly_op_calendar(self):
        return super()._compute_weekly_op_calendar()


class Picking(models.Model):
    _name = 'stock.picking'
    _inherit = ['stock.picking', 'step.weekly.operation.mixin']
    _weekly_date_field = 'scheduled_date'

    @api.model_create_multi
    def create(self, vals_list):
        # Stock sets scheduled_date after creating the picking and its moves.
        # Attach the planned OP only once that native inverse has completed.
        default_order = self.default_get(['weekly_op_id']).get('weekly_op_id', False)
        order_ids = [vals.get('weekly_op_id', default_order) for vals in vals_list]
        values = [dict(vals, weekly_op_id=False) for vals in vals_list]
        pickings = super().create(values)
        for picking, order_id in zip(pickings, order_ids):
            if order_id:
                picking.write({'weekly_op_id': order_id})
        return pickings

    @api.depends('scheduled_date', 'company_id')
    def _compute_weekly_op_calendar(self):
        return super()._compute_weekly_op_calendar()


class Bill(models.Model):
    _name = 'account.move'
    _inherit = ['account.move', 'step.weekly.operation.mixin']
    _weekly_date_field = 'invoice_date'

    @api.depends('invoice_date', 'company_id')
    def _compute_weekly_op_calendar(self):
        return super()._compute_weekly_op_calendar()


class Machinery(models.Model):
    _name = 'step.hrs.machinery'
    _inherit = ['step.hrs.machinery', 'step.weekly.operation.mixin']
    _weekly_date_field = 'date'

    @api.depends('date', 'company_id')
    def _compute_weekly_op_calendar(self):
        return super()._compute_weekly_op_calendar()


class Application(models.Model):
    _name = 'step.agriculture.application'
    _inherit = ['step.agriculture.application', 'step.weekly.operation.mixin']
    _weekly_date_field = 'fecha_hora_planificada'

    @api.depends('fecha_hora_planificada', 'company_id')
    def _compute_weekly_op_calendar(self):
        return super()._compute_weekly_op_calendar()


class Irrigation(models.Model):
    _name = 'step.agriculture.irrigation'
    _inherit = ['step.agriculture.irrigation', 'step.weekly.operation.mixin']
    _weekly_date_field = 'fecha_aplicacin'

    @api.depends('fecha_aplicacin', 'company_id')
    def _compute_weekly_op_calendar(self):
        return super()._compute_weekly_op_calendar()
