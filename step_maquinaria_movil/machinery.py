from math import isfinite
from uuid import UUID

from odoo import _, api, Command, fields, models
from odoo.exceptions import AccessError, ValidationError
from odoo.tools import float_compare


_TANK_POSTING = object()
_MOBILE_CAPTURE = object()


class ResCompany(models.Model):
    _inherit = "res.company"

    step_maq_enabled = fields.Boolean(string="Habilitar Steps MAQ")


class FleetVehicle(models.Model):
    _inherit = "fleet.vehicle"

    step_maq_last_tank_line_id = fields.Many2one(
        "step.hrs.machinery.line", string="Último cierre de estanque", readonly=True, copy=False, ondelete="restrict",
    )
    step_maq_tank_litres = fields.Float(
        related="step_maq_last_tank_line_id.step_maq_fuel_close", string="Saldo estanque (L)", readonly=True,
    )

    def _step_maq_hourly_fuel(self):
        self.ensure_one()
        category = self.category_id.with_company(self.company_id)
        if category.step_cost_by_kilometer:
            return 0
        return self.step_litros_hrmq or category.step_fuel_liters_per_hour

    def write(self, values):
        if "step_maq_last_tank_line_id" in values and self.env.context.get("step_maq_posting") is not _TANK_POSTING:
            raise AccessError(_("El saldo de estanque se actualiza al cerrar Horas Máquina."))
        return super().write(values)


class FleetVehicleOdometer(models.Model):
    _inherit = "fleet.vehicle.odometer"

    @api.model_create_multi
    def create(self, values_list):
        if self.env.context.get("step_maq_capture") is _MOBILE_CAPTURE:
            # The mobile operator is an employee on the machinery line. Writing the
            # odometer's related driver field would reassign the vehicle's contact.
            values_list = [dict(values) for values in values_list]
            for values in values_list:
                values.pop("driver_id", None)
        return super().create(values_list)


class MachineEntry(models.Model):
    _inherit = "step.hrs.machinery"

    step_maq_uuid = fields.Char(copy=False, readonly=True)
    step_maq_user_id = fields.Many2one("res.users", string="Registrado en Steps MAQ por", copy=False, readonly=True)
    step_maq_tank_posted = fields.Boolean(string="Estanque actualizado", copy=False, readonly=True)

    _sql_constraints = [
        ("step_maq_uuid_unique", "UNIQUE(company_id, step_maq_uuid)",
         "El registro de Steps MAQ ya fue recibido."),
    ]

    @api.model_create_multi
    def create(self, values_list):
        if any(values.get("step_maq_tank_posted") for values in values_list) or (
            self.env.context.get("step_maq_capture") is not _MOBILE_CAPTURE
            and any(values.get("step_maq_uuid") or values.get("step_maq_user_id") for values in values_list)
        ):
            raise AccessError(_("Los registros móviles se crean desde Steps MAQ."))
        return super().create(values_list)

    def write(self, values):
        if {"step_maq_uuid", "step_maq_user_id"} & values.keys():
            raise AccessError(_("No se puede cambiar el origen de un registro de Steps MAQ."))
        if "step_maq_tank_posted" in values and self.env.context.get("step_maq_posting") is not _TANK_POSTING:
            raise AccessError(_("Confirme el cierre del estanque desde el registro de horas."))
        posted = self.filtered("step_maq_tank_posted")
        if posted and (
            {"company_id", "date"} & values.keys() or values.get("state") in ("draft", "progress", "cancel")
        ):
            raise ValidationError(_("El cierre de estanque ya forma parte del historial de la máquina."))
        return super().write(values)

    @api.ondelete(at_uninstall=False)
    def _unlink_posted_maq(self):
        if any(self.mapped("step_maq_tank_posted")):
            raise ValidationError(_("No puede eliminar un cierre de estanque confirmado."))

    def action_listo(self):
        pending = self.filtered(lambda record: not record.step_maq_tank_posted)
        mobile = pending.filtered("step_maq_uuid")
        for record in mobile:
            line = record.hrs_machinery_line
            if len(line) != 1 or not line.step_maq_workorder_id:
                raise ValidationError(_("Un registro Steps MAQ debe conservar su máquina y su OT de Viveros."))
            line._step_maq_post_tank_balance()
        result = super(MachineEntry, pending).action_listo()
        mobile.with_context(step_maq_posting=_TANK_POSTING).write({"step_maq_tank_posted": True})
        return result

    @api.model
    def _step_maq_operators(self, operator_id=None):
        company = self.env.company
        public = self.env["hr.employee.public"].search(
            [("company_id", "=", company.id)] + ([("id", "=", operator_id)] if operator_id else [])
        )
        # Eligibility is a private HR field. Return only the public records already visible in this company.
        eligible = self.env["hr.employee"].sudo().search([
            ("id", "in", public.ids), ("company_id", "=", company.id), ("is_tractorista", "=", True),
        ])
        return public.browse(eligible.ids)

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
        operator_id = payload.get("operator_id")
        if type(operator_id) is not int or operator_id <= 0:
            raise ValidationError(_("Seleccione un operador habilitado."))
        operator = self._step_maq_operators(operator_id)
        if not operator:
            raise ValidationError(_("El operador ya no está habilitado en esta empresa."))
        labor = native("step.labor", "labor_id", [("company_id", "=", company.id), ("es_maquina", "=", True)])
        production = native("mrp.production", "production_id", [("company_id", "=", company.id), ("state", "not in", ["cancel", "done"])])
        workorder = native("mrp.workorder", "workorder_id", [("production_id", "=", production.id), ("state", "!=", "cancel")])
        start, end = litres_or_hours("odometer_start"), litres_or_hours("odometer_end")
        hours = litres_or_hours("hours")
        if end < start or hours <= 0:
            raise ValidationError(_("Indique horas positivas y un horómetro final igual o mayor al inicial."))
        opened, filled = litres_or_hours("fuel_open"), litres_or_hours("fuel_fill", 0)
        measured = payload.get("fuel_close") is not None
        rate = vehicle._step_maq_hourly_fuel()
        if not isfinite(rate) or rate <= 0:
            raise ValidationError(_("Configure los litros por hora de la máquina o de su categoría."))
        theoretical = hours * rate
        closing = litres_or_hours("fuel_close") if measured else opened + filled - theoretical
        if float_compare(closing, 0, precision_digits=3) < 0 or float_compare(closing, opened + filled, precision_digits=3) > 0:
            raise ValidationError(_("El saldo final debe estar entre cero y los litros iniciales más la recarga."))
        closing = max(closing, 0)
        return self.with_context(step_maq_capture=_MOBILE_CAPTURE).create({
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

    def _step_maq_post_tank_balance(self):
        self.ensure_one()
        vehicle = self.machinery_ids
        if self.company_id != vehicle.company_id:
            raise ValidationError(_("La máquina debe pertenecer a la empresa del registro."))
        vehicle.check_access("write")
        self.env.cr.execute("SELECT id FROM fleet_vehicle WHERE id = %s FOR UPDATE", [vehicle.id])
        vehicle.invalidate_recordset(["step_maq_last_tank_line_id"])
        last = vehicle.step_maq_last_tank_line_id
        if last and (
            self.date < last.date or float_compare(self.step_maq_fuel_open, last.step_maq_fuel_close, precision_digits=3)
        ):
            raise ValidationError(_("El saldo inicial debe coincidir con el último cierre de esta máquina. "
                                    "Revise la fecha y el saldo de apertura antes de confirmar."))
        opened, filled = self.step_maq_fuel_open, self.step_maq_fuel_fill
        rate = vehicle._step_maq_hourly_fuel()
        theoretical = self.hrs_maquina * rate
        closing = self.step_maq_fuel_close if self.step_maq_fuel_measured else opened + filled - theoretical
        if not all(isfinite(value) for value in (opened, filled, closing, theoretical)) or (
            min(opened, filled, theoretical) < 0 or self.hrs_maquina <= 0 or rate <= 0
            or float_compare(closing, 0, precision_digits=3) < 0
            or float_compare(closing, opened + filled, precision_digits=3) > 0
        ):
            raise ValidationError(_("Revise las horas, los litros de apertura, la recarga y el saldo medido."))
        self.write({
            "step_maq_fuel_expected": theoretical, "step_maq_fuel_close": max(closing, 0),
            "lrts_combustible": max(opened + filled - max(closing, 0), 0),
        })
        vehicle.with_context(step_maq_posting=_TANK_POSTING).write({"step_maq_last_tank_line_id": self.id})

    def write(self, values):
        fields_frozen = {"machinery_id", "machinery_ids", "employee_id", "labor_id", "hrs_maquina", "lrts_combustible",
                         "odometer_init", "odometer_end", "step_maq_production_id", "step_maq_workorder_id",
                         "step_maq_fuel_open", "step_maq_fuel_fill", "step_maq_fuel_expected",
                         "step_maq_fuel_measured", "step_maq_fuel_close"}
        if fields_frozen & values.keys() and any(self.machinery_id.mapped("step_maq_tank_posted")):
            raise ValidationError(_("El cierre de estanque ya fue confirmado."))
        return super().write(values)

    @api.ondelete(at_uninstall=False)
    def _unlink_posted_maq_line(self):
        if any(self.machinery_id.mapped("step_maq_tank_posted")):
            raise ValidationError(_("No puede eliminar una lectura confirmada de estanque."))

    @api.constrains("step_maq_workorder_id", "step_maq_production_id")
    def _check_step_maq_workorder(self):
        for line in self:
            if line.step_maq_workorder_id and line.step_maq_workorder_id.production_id != line.step_maq_production_id:
                raise ValidationError(_("La OT de Viveros debe pertenecer a la orden de fabricación indicada."))
