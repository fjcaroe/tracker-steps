import math

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError


class NurseryEquipment(models.Model):
    _inherit = "maintenance.equipment"

    step_nursery_capacity_per_hour = fields.Float(string="Capacidad hora", digits="Product Unit of Measure")
    step_nursery_spray_capacity = fields.Float(string="Capacidad del estanque de aplicación (L)", digits=(16, 3))

    @api.constrains("step_nursery_spray_capacity")
    def _check_nursery_spray_capacity(self):
        for equipment in self:
            if not math.isfinite(equipment.step_nursery_spray_capacity) or equipment.step_nursery_spray_capacity < 0:
                raise ValidationError(_("Revise la capacidad del estanque en litros."))

    step_nursery_capacity_uom_id = fields.Many2one(
        "uom.uom", string="Unidad de medida", ondelete="restrict",
        domain=[("step_quality_basis", "in", ("weight", "unit", "tray"))],
    )

    @api.constrains("step_nursery_capacity_per_hour", "step_nursery_capacity_uom_id")
    def _check_nursery_capacity(self):
        for equipment in self:
            capacity = equipment.step_nursery_capacity_per_hour
            unit = equipment.step_nursery_capacity_uom_id
            if not math.isfinite(capacity) or capacity < 0:
                raise ValidationError(_("La capacidad por hora debe ser finita y no negativa."))
            if (capacity and not unit) or (unit and unit.step_quality_basis not in ("weight", "unit", "tray")):
                raise ValidationError(_("Seleccione kilos, unidades o bandejas para la capacidad por hora."))

    step_nursery_interval_hours = fields.Float(string="Intervalo de mantención (h)")
    step_nursery_meter_hours = fields.Float(string="Lectura acumulada (h)", copy=False)
    step_nursery_serviced_hours = fields.Float(string="Última mantención (h)", copy=False, readonly=True)
    step_nursery_service_due = fields.Boolean(compute="_compute_nursery_service_due", string="Mantención por horas pendiente")

    @api.constrains("step_nursery_interval_hours", "step_nursery_meter_hours", "step_nursery_serviced_hours")
    def _check_nursery_hours(self):
        for equipment in self:
            if (equipment.step_nursery_interval_hours < 0
                    or equipment.step_nursery_meter_hours < equipment.step_nursery_serviced_hours):
                raise ValidationError(_("Revise el intervalo y la lectura acumulada del equipo."))

    @api.depends("step_nursery_interval_hours", "step_nursery_meter_hours", "step_nursery_serviced_hours")
    def _compute_nursery_service_due(self):
        for equipment in self:
            interval = equipment.step_nursery_interval_hours
            elapsed = equipment.step_nursery_meter_hours - equipment.step_nursery_serviced_hours
            equipment.step_nursery_service_due = interval > 0 and elapsed >= interval

    def action_step_nursery_service_request(self):
        self.ensure_one()
        self.check_access("write")
        self.env.cr.execute("SELECT id FROM maintenance_equipment WHERE id=%s FOR UPDATE", (self.id,))
        self.invalidate_recordset()
        if not self.step_nursery_service_due:
            raise UserError(_("El equipo aún no alcanza el intervalo de mantención."))
        requests = self.env["maintenance.request"]
        request = requests.search([
            ("equipment_id", "=", self.id), ("step_nursery_hour_service", "=", True), ("stage_id.done", "=", False),
        ], limit=1)
        if not request:
            request = requests.create({
                "name": _("Mantención por horas de %s", self.display_name),
                "equipment_id": self.id, "company_id": self.company_id.id,
                "maintenance_team_id": self.maintenance_team_id.id,
                "maintenance_type": "preventive", "step_nursery_hour_service": True,
            })
        return {"type": "ir.actions.act_window", "res_model": request._name, "res_id": request.id,
                "view_mode": "form", "target": "current"}


class NurseryMaintenanceRequest(models.Model):
    _inherit = "maintenance.request"

    step_nursery_hour_service = fields.Boolean(string="Mantención por horas", copy=False, readonly=True)

    def write(self, values):
        pending = self.filtered(lambda request: request.step_nursery_hour_service and not request.stage_id.done)
        result = super().write(values)
        if "stage_id" in values:
            for equipment in pending.filtered("stage_id.done").equipment_id:
                equipment.step_nursery_serviced_hours = equipment.step_nursery_meter_hours
        return result
