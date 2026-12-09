from datetime import datetime, time

from dateutil.relativedelta import relativedelta
from pytz import timezone

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError


HR_MANAGER = "hr.group_hr_manager"
FUND_FIELDS = {
    "indefinite": "plazo_indefinido_empleador",
    "indefinite_long": "plazo_indefinido_empleador_more_11",
    "fixed": "plazo_fijo_empleador",
    "project": "plazo_fijo_empleador",
}


class HrJob(models.Model):
    _inherit = "hr.job"

    step_cost_currency_id = fields.Many2one(related="company_id.currency_id", groups=HR_MANAGER)
    step_cost_period = fields.Date(string="Mes de estimación", groups=HR_MANAGER)
    step_cost_calendar_id = fields.Many2one("resource.calendar", string="Horario de trabajo",
                                            check_company=True, groups=HR_MANAGER)
    step_cost_scheme = fields.Selection([
        ("indefinite", "Plazo indefinido"),
        ("indefinite_long", "Plazo indefinido, 11 años o más"),
        ("fixed", "Plazo fijo"),
        ("project", "Obra o faena"),
    ], string="Tipo de contrato para el cálculo", groups=HR_MANAGER)
    step_cost_wage = fields.Monetary(string="Sueldo base", currency_field="step_cost_currency_id", groups=HR_MANAGER)
    step_cost_gratuity = fields.Monetary(string="Gratificación", currency_field="step_cost_currency_id", groups=HR_MANAGER)
    step_cost_other_taxable = fields.Monetary(string="Otros imponibles", currency_field="step_cost_currency_id", groups=HR_MANAGER)
    step_cost_other_nontaxable = fields.Monetary(string="Otros no imponibles", currency_field="step_cost_currency_id", groups=HR_MANAGER)
    step_cost_overtime_rate = fields.Float(string="Valor hora extra", digits=(16, 2), groups=HR_MANAGER)
    step_cost_overtime_limit = fields.Float(string="Horas extra máximas por día", default=2, groups=HR_MANAGER)
    step_cost_taxable = fields.Monetary(string="Total imponible", currency_field="step_cost_currency_id",
                                       compute="_compute_taxable", groups=HR_MANAGER)

    step_cost_status = fields.Char(string="Estado", compute="_compute_company_cost", groups=HR_MANAGER)
    step_cost_sis_rate = fields.Float(string="Tasa SIS (%)", compute="_compute_company_cost", groups=HR_MANAGER)
    step_cost_insurance_rate = fields.Float(string="Tasa seguro total (%)", compute="_compute_company_cost", groups=HR_MANAGER)
    step_cost_employer_rate = fields.Float(string="Tasa aporte patronal (%)", compute="_compute_company_cost", groups=HR_MANAGER)
    step_cost_vacation_rate = fields.Float(string="Factor feriado (%)", compute="_compute_company_cost", groups=HR_MANAGER)
    step_cost_ias_rate = fields.Float(string="Factor IAS (%)", compute="_compute_company_cost", groups=HR_MANAGER)
    step_cost_sis = fields.Monetary(string="SIS", currency_field="step_cost_currency_id", compute="_compute_company_cost", groups=HR_MANAGER)
    step_cost_insurance = fields.Monetary(string="Seguro social y cesantía", currency_field="step_cost_currency_id", compute="_compute_company_cost", groups=HR_MANAGER)
    step_cost_employer = fields.Monetary(string="Aporte patronal", currency_field="step_cost_currency_id", compute="_compute_company_cost", groups=HR_MANAGER)
    step_cost_vacation = fields.Monetary(string="Feriado proporcional", currency_field="step_cost_currency_id", compute="_compute_company_cost", groups=HR_MANAGER)
    step_cost_ias = fields.Monetary(string="IAS por obra o faena", currency_field="step_cost_currency_id", compute="_compute_company_cost", groups=HR_MANAGER)
    step_cost_workdays = fields.Integer(string="Días trabajables del mes", compute="_compute_company_cost", groups=HR_MANAGER)
    step_cost_workhours = fields.Float(string="Horas trabajables del mes", compute="_compute_company_cost", groups=HR_MANAGER)
    step_cost_monthly = fields.Monetary(string="Total costo mes", currency_field="step_cost_currency_id", compute="_compute_company_cost", groups=HR_MANAGER)
    step_cost_daily = fields.Float(string="Costo diario", digits=(16, 2), compute="_compute_company_cost", groups=HR_MANAGER)
    step_cost_hourly = fields.Float(string="Costo hora", digits=(16, 2), compute="_compute_company_cost", groups=HR_MANAGER)

    @api.constrains("step_cost_wage", "step_cost_gratuity", "step_cost_other_taxable", "step_cost_other_nontaxable",
                    "step_cost_overtime_rate", "step_cost_overtime_limit", "step_cost_calendar_id", "company_id")
    def _check_cost_inputs(self):
        self.sudo()._check_company(["step_cost_calendar_id"])
        for job in self.sudo():
            if min(job.step_cost_wage, job.step_cost_gratuity, job.step_cost_other_taxable,
                   job.step_cost_other_nontaxable, job.step_cost_overtime_rate, job.step_cost_overtime_limit) < 0:
                raise ValidationError(_("Los importes y las horas estimadas del cargo deben ser no negativos."))

    @api.depends("step_cost_wage", "step_cost_gratuity", "step_cost_other_taxable")
    def _compute_taxable(self):
        for job in self:
            job.step_cost_taxable = job.step_cost_wage + job.step_cost_gratuity + job.step_cost_other_taxable

    def _cost_work_time(self, month, end):
        self.ensure_one()
        calendar = self.step_cost_calendar_id or self.company_id.resource_calendar_id
        if not calendar:
            return 0, 0
        tz = timezone(calendar.tz or "UTC")
        start_at = tz.localize(datetime.combine(month, time.min))
        end_at = tz.localize(datetime.combine(end, time.min))
        intervals = calendar._work_intervals_batch(start_at, end_at, tz=tz)[False]
        return (len({start.astimezone(tz).date() for start, _, _ in intervals}),
                sum((stop - start).total_seconds() / 3600 for start, stop, _ in intervals))

    def _cost_parameters(self, month, end):
        self.ensure_one()
        if "previred.indicator" not in self.env:
            return False, _("Este ambiente requiere el maestro mensual de indicadores Previred.")
        indicator = self.env["previred.indicator"].sudo().search([
            ("date", ">=", month), ("date", "<", end),
        ], limit=2)
        if len(indicator) != 1:
            return False, _("Debe existir un único indicador Previred para el mes de estimación.")
        afc = indicator[FUND_FIELDS[self.step_cost_scheme]]
        company = self.company_id
        if "rate_base" not in company._fields or "rate_additional" not in company._fields or company.rate_base <= 0:
            return False, _("Configura las tasas base y adicional de la empresa para calcular el aporte patronal.")
        if not all(value > 0 for value in (indicator.tasa_sis, indicator.renta_protegida, indicator.expectativa_vida,
                                           afc, indicator.tope_afiliados_afp, indicator.tope_seguro_cesantia)):
            return False, _("Completa las tasas y los topes del indicador Previred seleccionado.")
        return (indicator, afc, company.rate_base + company.rate_additional), False

    def _company_cost_values(self):
        self.ensure_one()
        if not (self.company_id and self.step_cost_period and self.step_cost_scheme and self.step_cost_wage > 0):
            return {"step_cost_status": _("Indica empresa, mes, tipo de contrato y sueldo base.")}
        if self.company_id not in self.env.companies:
            return {"step_cost_status": _("Activa la empresa del cargo para revisar su costo.")}
        if self.step_cost_currency_id.name != "CLP":
            return {"step_cost_status": _("El cálculo usa pesos chilenos y requiere una empresa con moneda CLP.")}
        month = self.step_cost_period.replace(day=1)
        end = month + relativedelta(months=1)
        parameters, error = self._cost_parameters(month, end)
        if error:
            return {"step_cost_status": error}
        days, hours = self._cost_work_time(month, end)
        if not days or not hours:
            return {"step_cost_status": _("El horario no tiene días y horas trabajables para ese mes.")}
        indicator, afc_rate, employer_rate = parameters
        social_rate = indicator.renta_protegida + indicator.expectativa_vida
        pension_base = min(self.step_cost_taxable, indicator.tope_afiliados_afp)
        afc_base = min(self.step_cost_taxable, indicator.tope_seguro_cesantia)
        vacation_rate = 5.83
        ias_rate = 8.33 if self.step_cost_scheme == "project" else 0
        rounding = self.step_cost_currency_id.round
        sis = rounding(pension_base * indicator.tasa_sis / 100)
        insurance = rounding((pension_base * social_rate + afc_base * afc_rate) / 100)
        employer = rounding(pension_base * employer_rate / 100)
        vacation = rounding((self.step_cost_wage + self.step_cost_other_taxable) * vacation_rate / 100)
        ias = rounding(self.step_cost_taxable * ias_rate / 100)
        monthly = rounding(self.step_cost_taxable + self.step_cost_other_nontaxable + sis + insurance + employer + vacation + ias)
        return {
            "step_cost_status": False,
            "step_cost_sis_rate": indicator.tasa_sis,
            "step_cost_insurance_rate": social_rate + afc_rate,
            "step_cost_employer_rate": employer_rate,
            "step_cost_vacation_rate": vacation_rate,
            "step_cost_ias_rate": ias_rate,
            "step_cost_sis": sis,
            "step_cost_insurance": insurance,
            "step_cost_employer": employer,
            "step_cost_vacation": vacation,
            "step_cost_ias": ias,
            "step_cost_workdays": days,
            "step_cost_workhours": hours,
            "step_cost_monthly": monthly,
            "step_cost_daily": monthly / days,
            "step_cost_hourly": monthly / hours,
        }

    @api.depends("company_id", "company_id.currency_id", "company_id.resource_calendar_id",
                 "step_cost_calendar_id", "step_cost_period", "step_cost_scheme", "step_cost_wage",
                 "step_cost_other_taxable", "step_cost_taxable", "step_cost_other_nontaxable")
    def _compute_company_cost(self):
        names = ("step_cost_sis_rate", "step_cost_insurance_rate", "step_cost_employer_rate", "step_cost_vacation_rate",
                 "step_cost_ias_rate", "step_cost_sis", "step_cost_insurance", "step_cost_employer", "step_cost_vacation",
                 "step_cost_ias", "step_cost_workdays", "step_cost_workhours", "step_cost_monthly", "step_cost_daily", "step_cost_hourly")
        for job in self:
            defaults = dict.fromkeys(names, 0)
            job.update(defaults | job._company_cost_values())
