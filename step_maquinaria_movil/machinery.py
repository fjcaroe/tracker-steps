from math import isfinite
from uuid import UUID

from odoo import _, api, Command, fields, models
from odoo.exceptions import AccessError, ValidationError
from odoo.tools import float_compare


class ResCompany(models.Model):
    _inherit = "res.company"

    step_maq_enabled = fields.Boolean(string="Habilitar Steps MAQ")


class MachineEntry(models.Model):
    _inherit = "step.hrs.machinery"

    step_maq_uuid = fields.Char(copy=False, readonly=True)
    step_maq_user_id = fields.Many2one("res.users", string="Registrado en Steps MAQ por", copy=False, readonly=True)

    _sql_constraints = [
        ("step_maq_uuid_unique", "UNIQUE(company_id, step_maq_uuid)",
         "El registro de Steps MAQ ya fue recibido."),
    ]

    @api.model
    def _step_maq_create_entry(self, payload):
        company = self.env.company
        if not company.step_maq_enabled or not self.env.user.has_group("step_maquinaria_movil.group_maq_operator"):
            raise AccessError(_("Steps MAQ no está habilitado para este usuario y empresa."))
        if not isinstance(payload, dict) or (
            payload.get("company_id") != company.id or payload.get("user_id") != self.env.user.id
        ):
            raise ValidationError(_("Abra la sesión y la empresa en las que se guardó el registro."))
        try:
            client_uuid = str(UUID(payload.get("id") or ""))
            date = fields.Date.to_date(payload.get("date"))
        except (AttributeError, TypeError, ValueError):
            raise ValidationError(_("Revise la fecha y el identificador del registro.")) from None
        if not date or date > fields.Date.context_today(self):
            raise ValidationError(_("Ingrese una fecha de trabajo válida."))
        existing = self.search([("company_id", "=", company.id), ("step_maq_uuid", "=", client_uuid)], limit=1)
        if existing:
            existing.ensure_one()
            if existing.step_maq_user_id != self.env.user:
                raise AccessError(_("El registro pertenece a otro usuario."))
            return existing

        def native(model, key, domain):
            ident = payload.get(key)
            if type(ident) is not int or ident <= 0:
                raise ValidationError(_("Seleccione un registro válido del maestro."))
            selection = self.env[model].search([("id", "=", ident), *domain], limit=1)
            if not selection:
                raise ValidationError(_("Un registro de la captura ya no está disponible en esta empresa."))
            return selection

        def litres_or_hours(key, default=None):
            value = payload.get(key, default)
            if type(value) not in (int, float) or not isfinite(value) or value < 0:
                raise ValidationError(_("Use valores numéricos finitos y no negativos."))
            return value

        vehicle = native("fleet.vehicle", "vehicle_id", [("company_id", "=", company.id), ("es_maquina", "=", True)])
        operator = native("hr.employee", "operator_id", [("company_id", "=", company.id), ("is_tractorista", "=", True)])
        labor = native("step.labor", "labor_id", [("es_maquina", "=", True)])
        production = native("mrp.production", "production_id", [("company_id", "=", company.id), ("state", "not in", ["cancel", "done"])])
        workorder = native("mrp.workorder", "workorder_id", [("production_id", "=", production.id), ("state", "!=", "cancel")])
        start, end = litres_or_hours("odometer_start"), litres_or_hours("odometer_end")
        hours = litres_or_hours("hours")
        if end < start or hours <= 0:
            raise ValidationError(_("Indique horas positivas y un horómetro final igual o mayor al inicial."))
        opened, filled = litres_or_hours("fuel_open"), litres_or_hours("fuel_fill", 0)
        measured = payload.get("fuel_close") is not None
        category = vehicle.category_id.with_company(company)
        if category.step_cost_by_kilometer or category.step_fuel_liters_per_hour <= 0:
            raise ValidationError(_("Configure litros por hora en la categoría de la máquina."))
        theoretical = hours * category.step_fuel_liters_per_hour
        closing = litres_or_hours("fuel_close") if measured else opened + filled - theoretical
        if float_compare(closing, 0, precision_digits=3) < 0 or float_compare(closing, opened + filled, precision_digits=3) > 0:
            raise ValidationError(_("El saldo final debe estar entre cero y los litros iniciales más la recarga."))
        closing = max(closing, 0)
        return self.create({
            "company_id": company.id, "date": date,
            "step_maq_uuid": client_uuid, "step_maq_user_id": self.env.user.id,
            "hrs_machinery_line": [Command.create({
                "machinery_ids": vehicle.id, "employee_id": operator.id, "labor_id": labor.id,
                "odometer_init": start, "odometer_end": end, "hrs_maquina": hours,
                "lrts_combustible": max(opened + filled - closing, 0),
                "step_maq_production_id": production.id, "step_maq_workorder_id": workorder.id,
                "step_maq_fuel_open": opened, "step_maq_fuel_fill": filled, "step_maq_fuel_expected": theoretical,
                "step_maq_fuel_measured": measured, "step_maq_fuel_close": closing,
            })],
        })


class MachineEntryLine(models.Model):
    _inherit = "step.hrs.machinery.line"

    step_maq_production_id = fields.Many2one("mrp.production", string="Orden de fabricación",
                                           check_company=True, ondelete="restrict")
    step_maq_workorder_id = fields.Many2one("mrp.workorder", string="OT de Viveros",
                                          check_company=True, ondelete="restrict")
    step_maq_fuel_open = fields.Float(string="Litros iniciales", digits=(16, 3))
    step_maq_fuel_fill = fields.Float(string="Litros de recarga", digits=(16, 3))
    step_maq_fuel_expected = fields.Float(string="Consumo teórico (L)", digits=(16, 3), readonly=True)
    step_maq_fuel_measured = fields.Boolean(string="Saldo medido")
    step_maq_fuel_close = fields.Float(string="Saldo de la máquina (L)", digits=(16, 3))

    @api.constrains("step_maq_workorder_id", "step_maq_production_id")
    def _check_step_maq_workorder(self):
        for line in self:
            if line.step_maq_workorder_id and line.step_maq_workorder_id.production_id != line.step_maq_production_id:
                raise ValidationError(_("La OT de Viveros debe pertenecer a la orden de fabricación indicada."))
