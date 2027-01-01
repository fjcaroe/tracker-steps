from odoo import api, fields, models, _
from odoo.exceptions import UserError


class WeeklyPlan(models.Model):
    _inherit = "step.management.plan"

    def _weekly_calendar_bounds(self, season):
        self.ensure_one()
        master = self.budget_id.season_id
        if not master:
            return super()._weekly_calendar_bounds(season)
        if not master.start_date or not master.end_date or master.end_date < master.start_date:
            raise UserError(_("Defina el período de la temporada del presupuesto."))
        return master.start_date, master.end_date


class WeeklyPlanLine(models.Model):
    _inherit = "step.management.plan.line"

    activity_id = fields.Many2one(related="budget_line_id.activity_id", string="Actividad", store=True)
    season_id = fields.Many2one(related="plan_id.budget_id.season_id", string="Temporada", store=True)
    species_id = fields.Many2one("step.especie", string="Especie", compute="_compute_crop_dimensions", store=True)
    variety_id = fields.Many2one("step.variedad", string="Variedad", compute="_compute_crop_dimensions", store=True)

    @api.depends(
        "center_id.especie_id", "center_id.variedad_id",
        "budget_line_id.budget_id.template_id.species_id", "budget_line_id.budget_id.template_id.variety_id",
    )
    def _compute_crop_dimensions(self):
        for line in self:
            template = line.budget_line_id.budget_id.template_id
            line.species_id = line.center_id.especie_id or template.species_id
            line.variety_id = line.center_id.variedad_id or template.variety_id

    @api.depends("plan_id.budget_id.season_id.start_date", "plan_id.budget_id.season_id.end_date",
                 "budget_line_id.month_ids.period_date")
    def _compute_weekly_budget_values(self):
        super()._compute_weekly_budget_values()
