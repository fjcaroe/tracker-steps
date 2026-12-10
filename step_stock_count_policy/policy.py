from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError


MONTHS = [(str(n), name) for n, name in enumerate((
    "Enero", "Febrero", "Marzo", "Abril", "Mayo", "Junio", "Julio", "Agosto",
    "Septiembre", "Octubre", "Noviembre", "Diciembre",
), 1)]
WEEKDAYS = list(enumerate(("Lunes", "Martes", "Miércoles", "Jueves", "Viernes")))
WEEKS = [(str(n), name) for n, name in enumerate(("Primera", "Segunda", "Tercera", "Cuarta"), 1)]
CYCLES = {"monthly": 1, "quarterly": 3, "semiannual": 6, "annual": 12}


class CountPolicy(models.AbstractModel):
    _name = "step.stock.count.policy.mixin"
    _description = "Frecuencia de toma de inventario"

    step_count_frequency = fields.Selection([
        ("daily", "Diaria"), ("weekly", "Semanal"), ("monthly", "Mensual"),
        ("quarterly", "Trimestral"), ("semiannual", "Semestral"), ("annual", "Anual"),
    ], string="Política de inventario")
    step_count_weekday = fields.Selection([(str(key), value) for key, value in WEEKDAYS], string="Día de la semana")
    step_count_week = fields.Selection(WEEKS, string="Ocurrencia del día en el mes")
    step_count_month = fields.Selection(MONTHS, string="Mes ancla del ciclo")

    @api.constrains("step_count_frequency", "step_count_weekday", "step_count_week", "step_count_month")
    def _check_step_count_policy(self):
        for record in self:
            frequency = record.step_count_frequency
            if frequency and frequency != "daily" and not record.step_count_weekday:
                raise ValidationError(_("Seleccione el día de la semana."))
            if frequency in CYCLES and not record.step_count_week:
                raise ValidationError(_("Seleccione la ocurrencia del día en el mes."))
            if frequency in ("quarterly", "semiannual", "annual") and not record.step_count_month:
                raise ValidationError(_("Seleccione el mes ancla del ciclo."))

    def _step_count_dates(self, beginning, ending):
        self.ensure_one()
        frequency = self.step_count_frequency
        if not frequency:
            return []
        days = (beginning + timedelta(days=n) for n in range((ending - beginning).days + 1))
        if frequency == "daily":
            return list(days)
        dates = (day for day in days if day.weekday() == int(self.step_count_weekday))
        if frequency == "weekly":
            return list(dates)
        anchor = int(self.step_count_month or 1)
        return [day for day in dates if (day.month - anchor) % CYCLES[frequency] == 0
                and (day.day - 1) // 7 + 1 == int(self.step_count_week)]


class ProductCategory(models.Model):
    _name = "product.category"
    _inherit = ["product.category", "step.stock.count.policy.mixin"]


class ProductTemplate(models.Model):
    _name = "product.template"
    _inherit = ["product.template", "step.stock.count.policy.mixin"]

    step_count_override = fields.Boolean(string="Política propia")
    step_count_category_frequency = fields.Selection(related="categ_id.step_count_frequency",
                                                     string="Política de la categoría")
    step_count_category_weekday = fields.Selection(related="categ_id.step_count_weekday", string="Día de la semana")
    step_count_category_week = fields.Selection(related="categ_id.step_count_week", string="Ocurrencia del día en el mes")
    step_count_category_month = fields.Selection(related="categ_id.step_count_month", string="Mes ancla del ciclo")

    @api.constrains("step_count_override", "step_count_frequency")
    def _check_step_count_override(self):
        for record in self:
            if record.step_count_override and not record.step_count_frequency:
                raise ValidationError(_("Seleccione la política propia del producto."))

    def _step_count_effective_policy(self):
        self.ensure_one()
        return self if self.step_count_override else self.categ_id
