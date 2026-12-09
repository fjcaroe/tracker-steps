from odoo import _, api, fields, models
from odoo.exceptions import ValidationError


class PreviredIndicator(models.Model):
    _name = "previred.indicator"
    _description = "Indicadores previsionales Previred"
    _order = "date desc"

    name = fields.Char(string="Nombre", required=True)
    date = fields.Date(string="Mes", required=True, index=True)
    source_url = fields.Char(string="Fuente de Previred", required=True)
    tasa_sis = fields.Float(string="SIS (%)", required=True)
    renta_protegida = fields.Float(string="Rentabilidad protegida (%)", required=True)
    expectativa_vida = fields.Float(string="Expectativa de vida (%)", required=True)
    plazo_fijo_empleador = fields.Float(string="AFC empleador, plazo fijo (%)", required=True)
    plazo_indefinido_empleador = fields.Float(string="AFC empleador, plazo indefinido (%)", required=True)
    plazo_indefinido_empleador_more_11 = fields.Float(string="AFC empleador, desde 11 años (%)", required=True)
    tope_afiliados_afp = fields.Integer(string="Tope AFP (CLP)", required=True)
    tope_seguro_cesantia = fields.Integer(string="Tope AFC (CLP)", required=True)

    _sql_constraints = [
        ("unique_previred_month", "unique(date)", "Ya existe un indicador Previred para este mes."),
    ]

    @api.constrains("date", "tasa_sis", "renta_protegida", "expectativa_vida", "plazo_fijo_empleador",
                    "plazo_indefinido_empleador", "plazo_indefinido_empleador_more_11",
                    "tope_afiliados_afp", "tope_seguro_cesantia")
    def _check_month_and_rates(self):
        for record in self:
            if record.date.day != 1:
                raise ValidationError(_("Registra el primer día del mes de remuneración."))
            rates = (record.tasa_sis, record.renta_protegida, record.expectativa_vida,
                     record.plazo_fijo_empleador, record.plazo_indefinido_empleador,
                     record.plazo_indefinido_empleador_more_11)
            if any(not 0 <= rate <= 100 for rate in rates) or min(record.tope_afiliados_afp, record.tope_seguro_cesantia) <= 0:
                raise ValidationError(_("Verifica las tasas y los topes con la publicación de Previred."))


class Company(models.Model):
    _inherit = "res.company"

    rate_base = fields.Float(string="Tasa base (%)")
    rate_additional = fields.Float(string="Tasa adicional (%)")

    @api.constrains("rate_base", "rate_additional")
    def _check_employer_rates(self):
        for company in self:
            if min(company.rate_base, company.rate_additional) < 0 or company.rate_base + company.rate_additional > 100:
                raise ValidationError(_("La suma de tasas patronales debe estar entre 0 y 100 %."))
