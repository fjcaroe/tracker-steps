from odoo import api, fields, models, Command, _
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.addons.step_management_costs.models.operational_budget import (
    FROZEN_STATES, MANAGER_GROUP, PROTECTED_HEADER_FIELDS, REVISION_LINE_FIELDS,
)
from odoo.addons.step_management_costs.models.budget_import import MONTH_KEY_BY_NUMBER
from .template import season_months

PROTECTED_HEADER_FIELDS.update({'season_id','budget_version_id'})
REVISION_LINE_FIELDS.update({'origin_id','activity_id','calculation_uom_id','expected_kg'})


class Budget(models.Model):
    _inherit='step.management.operational.budget'
    season_id=fields.Many2one('step.temporada',string='Temporada',check_company=True)
    budget_version_id=fields.Many2one('step.management.budget.version',string='Versión presupuesto',check_company=True)
    crop_species_id = fields.Many2one('step.especie', string='Especie del presupuesto',
                                     compute='_compute_crop_species')

    def _crop_species(self, include_lines=True):
        self.ensure_one()
        centers = self.allocation_ids.center_id
        if include_lines:
            centers |= self.line_ids.center_id
        return self.template_id.species_id | centers.especie_id

    @api.depends('budget_type', 'template_id.species_id', 'allocation_ids.center_id.especie_id',
                 'line_ids.center_id.especie_id')
    def _compute_crop_species(self):
        for budget in self:
            species = budget._crop_species()
            budget.crop_species_id = species if budget.budget_type == 'agricultural' and len(species) == 1 else False

    def _check_single_crop_species(self, include_lines=True):
        for budget in self.filtered(lambda record: record.budget_type == 'agricultural'):
            species = budget._crop_species(include_lines=include_lines)
            if len(species) > 1:
                raise ValidationError(_('El presupuesto agrícola debe corresponder a una sola especie. '
                                        'Seleccione una plantilla y centros de costo de esa especie.'))
            if budget.season_id and not species:
                raise ValidationError(_('Seleccione la especie del presupuesto agrícola en su plantilla.'))


    @api.model_create_multi
    def create(self,vals_list):
        for vals in vals_list:
            template=self.env['step.management.budget.template'].browse(vals.get('template_id'))
            season=self.env['step.temporada'].browse(vals.get('season_id')) or template.season_id
            if season:
                vals.setdefault('season_id',season.id)
                vals.setdefault('season',season.name)
            if template.budget_version_id:vals.setdefault('budget_version_id',template.budget_version_id.id)
        return super().create(vals_list)

    @api.onchange('season_id')
    def _onchange_season_snapshot(self):
        for row in self:
            if row.season_id:row.season=row.season_id.name

    @api.constrains('budget_type','template_id','import_id')
    def _check_budget_type_consistency(self):
        for record in self:
            if record.budget_type=='general' and record.import_id and not record.template_id:continue
            super(Budget,record)._check_budget_type_consistency()

    @api.onchange('template_id')
    def _onchange_design_template(self):
        for row in self:
            if row.template_id.season_id:
                row.season_id=row.template_id.season_id
                row.season=row.template_id.season_id.name
                row.budget_version_id=row.template_id.budget_version_id

    def _season_date_range(self):
        self.ensure_one()
        return (self.season_id.start_date,self.season_id.end_date) if self.season_id else super()._season_date_range()

    def action_generate_lines(self):
        for record in self:
            if record.budget_type=='general':
                record.action_prepare_general()
                continue
            record._check_single_crop_species(include_lines=False)
            template=record.template_id
            if not template.season_id:
                super(Budget,record).action_generate_lines();continue
            record._ensure_transition(('draft','calculated'),_('calcular'))
            if record.import_id:raise UserError(_('Edite los registros de la carga Excel.'))
            template._validate_design()
            if record.season_id and record.season_id!=template.season_id:raise ValidationError(_('La plantilla y el presupuesto deben usar la misma temporada.'))
            if not record.allocation_ids or any(a.hectares<=0 for a in record.allocation_ids):raise ValidationError(_('Seleccione centros con hectáreas mayores que cero.'))
            commands=[]
            for allocation in record.allocation_ids:
                scale=allocation.hectares/template.base_hectares
                for line in template.line_ids:
                    commands.append(Command.create({'center_id':allocation.center_id.id,'template_line_id':line.id,
                        'category':line.origin_id.category,'origin_id':line.origin_id.id,'group_id':line.group_id.id,
                        'indicator':line.indicator,'activity_id':line.activity_id.id,'product_id':line.product_id.id,'uom_id':line.uom_id.id,
                        'calculation_uom_id':line.calculation_uom_id.id,'hectares':allocation.hectares,
                        'expected_kg':(template.base_kg or template.expected_yield_kg_ha*template.base_hectares)*scale,
                        'quantity_per_ha':line.quantity_per_ha,'quantity':line.calculation_quantity*scale,
                        'unit_price':line.calculation_unit_price,'calculation_mode':'quantity',
                        'month_ids':[Command.create({'month':MONTH_KEY_BY_NUMBER[m.period_date.month],'period_date':m.period_date,
                            'quantity':m.quantity*scale,'unit_price':line.calculation_unit_price}) for m in line.month_ids]}))
            record.line_ids.unlink()
            record.write({'season_id':template.season_id.id,'season':template.season_id.name,'budget_version_id':record.budget_version_id.id or template.budget_version_id.id,
                'line_ids':commands,'state':'calculated','conversion_rate_type':'estimated'})
        return True

    def _revision_line_commands(self):
        commands=super()._revision_line_commands()
        for line,command in zip(self.line_ids,commands):
            for month,mcommand in zip(line.month_ids,command[2]['month_ids']):mcommand[2]['period_date']=month.period_date
        return commands

    def action_approve(self):
        self._check_single_crop_species()
        for row in self.filtered('season_id'):
            periods=set(season_months(row.season_id))
            if any(not m.period_date or m.period_date not in periods for m in row.line_ids.month_ids):raise ValidationError(_('Complete el año-mes de todas las distribuciones de la temporada.'))
        return super().action_approve()


class BudgetLine(models.Model):
    _inherit='step.management.budget.line'
    origin_id=fields.Many2one('step.management.budget.origin',string='Origen presupuesto')
    activity_id=fields.Many2one('account.analytic.account',string='Actividad',check_company=True)
    calculation_uom_id=fields.Many2one('step.management.budget.calculation.uom',string='UdM cálculo')
    expected_kg=fields.Float(string='Kilos estimados del centro')

    @api.model
    def action_open_activity_catalog(self):
        if not self.env.user.has_group(MANAGER_GROUP):
            raise AccessError(_('Necesita el perfil de administrador de Gestión y Costos.'))
        action = self.env['ir.actions.actions']._for_xml_id('step_budget_design.activity_catalog_window')
        # An activity account can be managed without granting access to edit analytic plans.
        plans = self.env['account.analytic.plan'].sudo().search([('name', '=', 'Actividad')], limit=2)
        action['context'] = {'default_plan_id': plans.id} if len(plans) == 1 else {'create': False}
        return action

    @api.onchange('group_id')
    def _onchange_group_product(self):
        for line in self:
            if line.product_id and (
                not line.group_id or line.product_id.management_budget_group_id != line.group_id
            ):
                line.product_id = False

    @api.constrains(
        'month_ids', 'quantity', 'uom_id', 'unit_price', 'direct_amount',
        'calculation_mode',
    )
    def _check_monthly_distribution(self):
        # Saving the form writes the nested monthly rows before all stored
        # totals are recomputed. Manual budgets already reconcile every line
        # once the edit is complete, at validation and again at approval.
        strict_lines = self.filtered(
            lambda line: line.budget_id.budget_type != 'general'
            or line.budget_id.import_id
        )
        super(BudgetLine, strict_lines)._check_monthly_distribution()

    @api.model_create_multi
    def create(self,vals_list):
        for vals in vals_list:
            origin=self.env['step.management.budget.origin'].browse(vals.get('origin_id')) or self.env['step.management.budget.group'].browse(vals.get('group_id')).origin_id
            if origin:
                vals.setdefault('origin_id',origin.id)
                vals.setdefault('category',origin.category)
        return super().create(vals_list)

    @api.onchange('group_id','origin_id')
    def _onchange_origin_category(self):
        for row in self:
            if not row.origin_id and row.group_id.origin_id:row.origin_id=row.group_id.origin_id
            if row.origin_id:row.category=row.origin_id.category

    def write(self,vals):
        if {'origin_id','activity_id','calculation_uom_id','expected_kg'}.intersection(vals) and any(r.budget_id.state in FROZEN_STATES for r in self):raise UserError(_('Cree una revisión para cambiar el detalle aprobado.'))
        return super().write(vals)


class BudgetMonth(models.Model):
    _inherit='step.management.budget.month'
    _order='period_date, id'
    period_date=fields.Date(string='Año-mes',index=True)

    @api.depends('month','budget_id.season','budget_id.date','period_date')
    def _compute_conversion_date(self):
        super()._compute_conversion_date()
        for row in self.filtered('period_date'):row.conversion_date=row.period_date

    @api.constrains('period_date','budget_id','month')
    def _check_design_period(self):
        for row in self.filtered('period_date'):
            if row.period_date.day!=1 or MONTH_KEY_BY_NUMBER[row.period_date.month]!=row.month:raise ValidationError(_('El mes debe coincidir con la fecha año-mes.'))
            if row.budget_id.season_id and row.period_date not in season_months(row.budget_id.season_id):raise ValidationError(_('El mes está fuera de la temporada.'))

    def write(self,vals):
        if 'period_date' in vals and any(r.budget_id.state in FROZEN_STATES for r in self):raise UserError(_('Cree una revisión para cambiar los meses aprobados.'))
        return super().write(vals)
