"""One native OP per budget and ISO week; existing center OPs keep their identity."""
from datetime import date, timedelta

from odoo import api, fields, models, _
from odoo.exceptions import UserError, ValidationError
from odoo.addons.step_management_costs.models.production_order import PROTECTED_HEADER_FIELDS

PROTECTED_HEADER_FIELDS.update({'budget_id', 'plan_id'})


class ProductionOrder(models.Model):
    _inherit = 'step.management.production.order'

    center_id = fields.Many2one(required=False)
    budget_id = fields.Many2one('step.management.operational.budget', string='Presupuesto',
                               check_company=True, ondelete='restrict', index=True, copy=True)
    plan_id = fields.Many2one('step.management.plan', string='Plan de tareas',
                             check_company=True, ondelete='restrict', copy=True)
    center_ids = fields.Many2many('account.analytic.account', compute='_compute_weekly_centers',
                                 string='Centros de costo')

    @api.depends('line_ids.plan_line_id.center_id', 'center_id')
    def _compute_weekly_centers(self):
        for order in self:
            order.center_ids = order.line_ids.plan_line_id.center_id | order.center_id

    def init(self):
        super().init()
        self.env.cr.execute("""CREATE UNIQUE INDEX IF NOT EXISTS step_weekly_budget_op_identity
            ON step_management_production_order (company_id, budget_id, iso_year, iso_week)
            WHERE budget_id IS NOT NULL AND state IN ('draft', 'authorized') AND revision_of_id IS NULL""")
        self.env.cr.execute("""CREATE UNIQUE INDEX IF NOT EXISTS step_weekly_budget_op_authorized
            ON step_management_production_order (company_id, budget_id, iso_year, iso_week)
            WHERE budget_id IS NOT NULL AND state = 'authorized'""")

    @api.constrains('budget_id', 'plan_id', 'center_id', 'company_id')
    def _check_weekly_identity(self):
        for order in self:
            if order.budget_id:
                if order.center_id or not order.plan_id or order.plan_id.budget_id != order.budget_id:
                    raise ValidationError(_('La OP semanal agrupa el presupuesto completo y requiere su plan de tareas.'))
            elif not order.center_id:
                raise ValidationError(_('Seleccione un centro de costo para una OP sin presupuesto.'))

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('budget_id') and vals.get('name', _('Nuevo')) == _('Nuevo'):
                serial = self.env['ir.sequence'].next_by_code('step.management.weekly.production.order')
                budget = self.env['step.management.operational.budget'].browse(vals['budget_id'])
                budget._check_single_crop_species()
                species = budget.crop_species_id or budget.line_ids.center_id.especie_id
                label = ', '.join(sorted(set(species.mapped('name')))) or budget.description
                if len(species) == 1:
                    vals.setdefault('species', species.name)
                vals['name'] = 'OP W%02d-%s %s' % (vals['iso_week'], serial, label)
        return super().create(vals_list)

    def _build_op_commands(self):
        self.ensure_one()
        if not self.budget_id:
            commands, monday, sunday, _fingerprint = super()._build_op_commands()
            commands = [command for command in commands if not (
                command[2].get('plan_line_id') and
                self.env['step.management.production.order.line'].search_count([
                    ('plan_line_id', '=', command[2]['plan_line_id']),
                    ('order_id.budget_id', '!=', False), ('order_id.state', '=', 'authorized')], limit=1)
            )]
            return commands, monday, sunday, self._op_fingerprint(commands)
        if self.state != 'draft':
            raise UserError(_('Sólo puede generar una OP en borrador.'))
        self.budget_id._check_single_crop_species()
        plan = self.plan_id
        if plan.state == 'cancelled' or self.budget_id.state not in ('approved', 'closed', 'superseded'):
            raise UserError(_('La OP requiere planificación vigente y presupuesto aprobado.'))
        monday = date.fromisocalendar(self.iso_year, self.iso_week, 1)
        start, end = plan._weekly_calendar_bounds(plan.season or self.budget_id.season)
        if monday > end or monday + timedelta(days=6) < start:
            raise UserError(_('La semana está fuera de la temporada del presupuesto.'))
        tasks = plan.line_ids.filtered(lambda task: task.generated and task.state != 'cancelled'
                    and (task.iso_year, task.iso_week) == (self.iso_year, self.iso_week))
        commands = []
        for task in tasks.sorted('id'):
            source = task.budget_line_id
            if source.budget_id != self.budget_id or task.company_id != self.company_id:
                raise ValidationError(_('La tarea no pertenece al presupuesto y empresa de la OP.'))
            commands.append((0, 0, {
                'source_type': 'plan_line', 'plan_line_id': task.id, 'description': task.indicator,
                'activity': source.activity, 'product_id': source.product_id.id,
                'uom_id': task.uom_id.id, 'quantity': task.quantity, 'budget_group_id': source.group_id.id,
            }))
        return commands, monday, monday + timedelta(days=6), self._op_fingerprint(commands)

    def _op_fingerprint(self, commands):
        # Native source IDs and quantities identify every included center/species.
        if self.budget_id:
            commands = list(commands) + [(0, 0, {'budget_id': self.budget_id.id, 'plan_id': self.plan_id.id})]
        return super()._op_fingerprint(commands)

    def _build_snapshot_payload(self):
        payload = super()._build_snapshot_payload()
        if self.budget_id:
            payload.update(budget=self.budget_id.display_name, plan=self.plan_id.display_name,
                           center=', '.join(self.center_ids.mapped('display_name')),
                           farm=', '.join(sorted(set(filter(None, self.center_ids.mapped('farm'))))),
                           species=', '.join(sorted(set(filter(None, self.center_ids.mapped('species'))))))
            for item, line in zip(payload['lines'], self.line_ids.sorted(key=lambda row: (row.source_type, row.id))):
                item.update(center=line.plan_line_id.center_id.display_name,
                            species=line.plan_line_id.species_id.display_name or '',
                            variety=line.plan_line_id.variety_id.display_name or '')
                item['description'] = '%s: %s' % (item['center'], item['description'])
        return payload

    def action_authorize(self):
        for order in self.filtered('budget_id'):
            commands, _monday, _sunday, _fingerprint = order._build_op_commands()
            expected = [values for _op, _zero, values in commands]
            actual = []
            for line in order.line_ids.sorted(key=lambda row: row.plan_line_id.id):
                actual.append({key: (line[key].id if line._fields[key].type == 'many2one' else line[key])
                               for key in expected[0]} if expected else {})
            if actual != expected:
                raise UserError(_('Las líneas de la OP difieren de las tareas de origen. Genere una vista previa nueva.'))
        return super().action_authorize()


class ProductionOrderLine(models.Model):
    _inherit = 'step.management.production.order.line'

    weekly_center_id = fields.Many2one(related='plan_line_id.center_id', string='Centro de costo')
    weekly_activity_id = fields.Many2one(related='plan_line_id.activity_id', string='Actividad del presupuesto')
    weekly_species_id = fields.Many2one(related='plan_line_id.species_id', string='Especie')
    weekly_variety_id = fields.Many2one(related='plan_line_id.variety_id', string='Variedad')


class Plan(models.Model):
    _inherit = 'step.management.plan'

    production_order_ids = fields.One2many('step.management.production.order', 'plan_id', string='OP semanales')

    def action_plan(self):
        for plan in self.filtered('budget_id'):
            self.env['step.management.production.order']._ensure_approver()
            plan.budget_id._check_single_crop_species()
            if plan.state not in ('draft', 'planned'):
                raise UserError(_('Sólo se puede confirmar un plan en borrador o planificado.'))
            # All plans of the same budget serialize before testing/creating OPs.
            self.env.cr.execute('SELECT id FROM step_management_operational_budget WHERE id=%s FOR UPDATE',
                                [plan.budget_id.id])
            tasks = plan.line_ids.filtered(lambda task: task.generated and task.state != 'cancelled')
            if not tasks or tasks.filtered('calendar_mismatch'):
                raise UserError(_('Genere y confirme la vista previa de las tareas con el calendario vigente.'))
            if self.env['step.management.production.order.line'].search_count([
                    ('plan_line_id', 'in', tasks.ids), ('order_id.budget_id', '=', False),
                    ('order_id.state', 'in', ['authorized', 'superseded'])], limit=1):
                raise UserError(_('Las tareas ya tienen una OP histórica autorizada. Conserve esa trazabilidad y prepare otro plan.'))
            for year, week in sorted(set((task.iso_year, task.iso_week) for task in tasks)):
                order = self.env['step.management.production.order'].search([
                    ('budget_id', '=', plan.budget_id.id), ('iso_year', '=', year), ('iso_week', '=', week),
                    ('state', 'in', ['draft', 'authorized'])], limit=1)
                if order and order.plan_id != plan:
                    raise UserError(_('El presupuesto y semana ya tienen una OP en otro plan: %s', order.display_name))
                if not order:
                    order = self.env['step.management.production.order'].create({
                        'company_id': plan.company_id.id, 'budget_id': plan.budget_id.id, 'plan_id': plan.id,
                        'season': plan.season or plan.budget_id.season, 'iso_year': year, 'iso_week': week,
                    })
                if order.state == 'draft':
                    order._apply_op_commands(*order._build_op_commands())
                    order.action_authorize()
        return super().action_plan()

    def write(self, vals):
        if {'budget_id', 'company_id', 'season', 'line_ids', 'center_ids'} & vals.keys() or vals.get('state') == 'cancelled':
            if any(plan.production_order_ids.filtered(lambda op: op.state in ('authorized', 'superseded')) for plan in self):
                raise UserError(_('El plan tiene OP autorizadas; conserve sus fuentes y utilice una revisión.'))
        return super().write(vals)


class PlanLine(models.Model):
    _inherit = 'step.management.plan.line'

    def _check_authorized_source(self):
        budgets = self.plan_id.budget_id
        if budgets:
            self.env.cr.execute('SELECT id FROM step_management_operational_budget WHERE id IN %s ORDER BY id FOR UPDATE',
                                [tuple(budgets.ids)])
        if self.env['step.management.production.order.line'].search_count([
                ('plan_line_id', 'in', self.ids), ('order_id.state', 'in', ['authorized', 'superseded'])], limit=1):
            raise UserError(_('La tarea forma parte de una OP autorizada. Conserve su historial y utilice una revisión.'))

    @api.model_create_multi
    def create(self, vals_list):
        plans = self.env['step.management.plan'].browse([vals['plan_id'] for vals in vals_list if vals.get('plan_id')])
        if any(plan.production_order_ids.filtered(lambda op: op.state in ('authorized', 'superseded')) for plan in plans):
            raise UserError(_('El plan tiene OP autorizadas. Prepare una revisión para agregar tareas.'))
        return super().create(vals_list)

    def write(self, vals):
        if vals.get('plan_id'):
            target = self.env['step.management.plan'].browse(vals['plan_id'])
            if target.production_order_ids.filtered(lambda op: op.state in ('authorized', 'superseded')):
                raise UserError(_('El plan de destino tiene OP autorizadas. Prepare una revisión.'))
        if set(vals) - {'state', 'notes', 'responsible_id'}:
            self._check_authorized_source()
        return super().write(vals)

    def unlink(self):
        self._check_authorized_source()
        return super().unlink()
