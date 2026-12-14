from math import isfinite

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError
from odoo.tools.float_utils import float_compare, float_round


class ResCompany(models.Model):
    _inherit = "res.company"

    step_maq_nursery_enabled = fields.Boolean(string="Registro de maquinaria de vivero")


class MachineryHours(models.Model):
    _inherit = "step.hrs.machinery"

    step_maq_company_id = fields.Many2one(related="company_id")
    step_maq_nursery_enabled = fields.Boolean(related="company_id.step_maq_nursery_enabled")


class MachineryHoursLine(models.Model):
    _inherit = "step.hrs.machinery.line"

    step_maq_production_id = fields.Many2one("mrp.production", string="MO de Viveros",
                                           ondelete="restrict", check_company=True, index="btree_not_null")
    step_maq_workorder_id = fields.Many2one("mrp.workorder", string="OT de Viveros",
                                          ondelete="restrict", check_company=True, index="btree_not_null")
    step_maq_fuel_source = fields.Selection([
        ("estimate", "Consumo teórico"),
        ("actual", "Consumo real medido"),
        ("closing", "Saldo final medido"),
    ], string="Control de combustible por estanque")
    step_maq_fuel_opening = fields.Float(string="Saldo inicial (L)", digits=(16, 3))
    step_maq_fuel_refill = fields.Float(string="Carga (L)", digits=(16, 3))
    step_maq_fuel_rate = fields.Float(string="Estándar (L/h)", digits=(16, 3))
    step_maq_fuel_reading = fields.Float(string="Lectura real (L)", digits=(16, 3))
    step_maq_fuel_estimated = fields.Float(string="Consumo teórico (L)", digits=(16, 3), compute="_compute_maq_fuel")
    step_maq_fuel_used = fields.Float(string="Consumo aplicado (L)", digits=(16, 3), compute="_compute_maq_fuel")
    step_maq_fuel_adjustment = fields.Float(string="Ajuste al teórico (L)", digits=(16, 3), compute="_compute_maq_fuel")
    step_maq_fuel_closing = fields.Float(string="Saldo final (L)", digits=(16, 3), compute="_compute_maq_fuel")

    @api.onchange("step_maq_production_id")
    def _onchange_maq_production(self):
        if self.step_maq_workorder_id.production_id != self.step_maq_production_id:
            self.step_maq_workorder_id = False

    @api.onchange("machinery_ids", "step_maq_fuel_source")
    def _onchange_maq_fuel_source(self):
        if self.step_maq_fuel_source and self.machinery_ids:
            company = self.company_id or self.machinery_id.company_id or self.env.company
            category = self.machinery_ids.category_id.with_company(company)
            self.step_maq_fuel_rate = category.step_fuel_liters_per_hour

    @api.depends("step_maq_fuel_source", "step_maq_fuel_opening", "step_maq_fuel_refill",
                 "step_maq_fuel_rate", "step_maq_fuel_reading", "hrs_maquina")
    def _compute_maq_fuel(self):
        for line in self:
            available = line.step_maq_fuel_opening + line.step_maq_fuel_refill
            estimate = float_round(line.hrs_maquina * line.step_maq_fuel_rate, precision_digits=3)
            actual = {"estimate": estimate, "actual": line.step_maq_fuel_reading,
                      "closing": available - line.step_maq_fuel_reading}.get(line.step_maq_fuel_source, 0)
            line.step_maq_fuel_estimated = estimate
            line.step_maq_fuel_used = actual
            line.step_maq_fuel_adjustment = actual - estimate
            line.step_maq_fuel_closing = available - actual

    @api.constrains("step_maq_production_id", "step_maq_workorder_id", "step_maq_fuel_source", "machinery_id",
                    "machinery_ids", "step_maq_fuel_opening", "step_maq_fuel_refill", "step_maq_fuel_rate",
                    "step_maq_fuel_reading", "hrs_maquina")
    def _check_maq_record(self):
        for line in self:
            production, workorder = line.step_maq_production_id, line.step_maq_workorder_id
            if not (production or workorder or line.step_maq_fuel_source):
                continue
            if not line.company_id.step_maq_nursery_enabled:
                raise ValidationError(_("Habilite el registro de maquinaria de vivero para esta empresa."))
            if production and production.company_id != line.company_id:
                raise ValidationError(_("La MO pertenece a otra empresa."))
            if workorder and (not production or workorder.production_id != production):
                raise ValidationError(_("Seleccione una OT de la MO indicada."))
            if not line.step_maq_fuel_source:
                continue
            if line.machinery_ids.company_id != line.company_id:
                raise ValidationError(_("El estanque debe corresponder a una máquina de la empresa."))
            readings = (line.step_maq_fuel_opening, line.step_maq_fuel_refill,
                        line.step_maq_fuel_rate, line.step_maq_fuel_reading, line.hrs_maquina)
            if not all(isfinite(value) and value >= 0 for value in readings):
                raise ValidationError(_("Los litros, horas y estándar deben ser valores finitos y no negativos."))
            if line.step_maq_fuel_source == "estimate" and line.hrs_maquina and not line.step_maq_fuel_rate:
                raise ValidationError(_("Indique el estándar de litros por hora de la máquina."))
            if min(float_compare(line.step_maq_fuel_used, 0, precision_digits=3),
                   float_compare(line.step_maq_fuel_closing, 0, precision_digits=3)) < 0:
                raise ValidationError(_("La lectura y el consumo deben estar entre cero y los litros disponibles."))

    def _apply_standard_cost(self):
        for line in self.filtered("step_maq_fuel_source"):
            if not line.hrs_maquina and line.odometer_end > line.odometer_init:
                line.hrs_maquina = line.odometer_end - line.odometer_init
            line.lrts_combustible = line.step_maq_fuel_used
        return super()._apply_standard_cost()
