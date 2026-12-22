from collections import defaultdict
from math import isfinite

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, ValidationError
from odoo.tools import float_compare


class NurseryIrrigationDestination(models.Model):
    _inherit = "step.agriculture.irrigation.schedule"

    step_nursery_greenhouse_id = fields.Many2one(
        "stock.location", string="Invernadero", ondelete="restrict",
    )
    step_nursery_excluded = fields.Boolean(
        string="Excluir", default=False, help="Retira este destino del borrador sin eliminar la jornada.",
    )

    @api.onchange("step_nursery_greenhouse_id")
    def _onchange_greenhouse(self):
        if (self.irrigation_id.step_nursery_fertigation
                and self.sector_riego_id.step_nursery_greenhouse_id != self.step_nursery_greenhouse_id):
            self.sector_riego_id = False
            self.vlvula_id = False

    @api.onchange("sector_riego_id")
    def _onchange_sector(self):
        if self.irrigation_id.step_nursery_fertigation and self.vlvula_id.sector_id != self.sector_riego_id:
            self.vlvula_id = False

    def _check_nursery_destination(self):
        for row in self:
            greenhouse, sector, valve = row.step_nursery_greenhouse_id, row.sector_riego_id, row.vlvula_id
            if not row.irrigation_id.step_nursery_fertigation:
                if greenhouse or row.step_nursery_excluded:
                    raise ValidationError(_("El destino de vivero requiere un registro de fertirriego."))
                continue
            company = row.irrigation_id.company_id
            for record in (greenhouse, sector, valve):
                if record:
                    record.check_access("read")
            if (not greenhouse or greenhouse.company_id != company or not greenhouse.active
                    or greenhouse.usage != "internal" or greenhouse.step_nursery_tray_capacity <= 0):
                raise ValidationError(_("Indique un invernadero activo de la empresa del riego."))
            if sector and (not sector.active or sector.company_id != company or sector.step_nursery_greenhouse_id != greenhouse):
                raise ValidationError(_("El sector debe pertenecer al invernadero y a la empresa del riego."))
            if valve and (not sector or valve.sector_id != sector):
                raise ValidationError(_("La válvula debe pertenecer al sector seleccionado."))
            if not isfinite(row.litros_riego) or row.litros_riego <= 0:
                raise ValidationError(_("Indique litros positivos para cada destino preliminar."))

    @api.model_create_multi
    def create(self, vals_list):
        parent_ids = {vals.get("irrigation_id", self.env.context.get("default_irrigation_id")) for vals in vals_list}
        self.env["step.agriculture.irrigation"].browse(sorted(parent_ids - {None, False}))._lock_nursery_destinations()
        rows = super().create(vals_list)
        rows._check_nursery_destination()
        return rows

    def write(self, vals):
        if "irrigation_id" in vals:
            target = self.env["step.agriculture.irrigation"].browse(vals["irrigation_id"])
            if self.filtered(lambda row: row.irrigation_id != target and (
                    row.irrigation_id.step_nursery_fertigation or target.step_nursery_fertigation)):
                raise ValidationError(_("No traslade destinos entre registros. Excluya la línea en su borrador."))
        self.irrigation_id._lock_nursery_destinations()
        result = super().write(vals)
        self._check_nursery_destination()
        return result

    @api.ondelete(at_uninstall=False)
    def _unlink_nursery_destination(self):
        self.irrigation_id._lock_nursery_destinations()


class NurseryIrrigationDestinations(models.Model):
    _inherit = "step.agriculture.irrigation"

    step_nursery_prep_room_id = fields.Many2one(
        "stock.location", string="Sala de preparación", ondelete="restrict", copy=False,
        help="La ubicación de origen de cada insumo se indica en Productos.",
    )
    step_nursery_planned_liters = fields.Float(
        string="Litros en destinos preliminares", compute="_compute_nursery_planned_liters",
    )

    @api.depends("schedule_ids.litros_riego", "schedule_ids.step_nursery_excluded")
    def _compute_nursery_planned_liters(self):
        for irrigation in self:
            irrigation.step_nursery_planned_liters = sum(
                row.litros_riego for row in irrigation.schedule_ids if not row.step_nursery_excluded
            )

    def _check_nursery_destination_access(self):
        if not self.env.su and not self.env.user.has_group("step_nursery_operations.group_nursery_operator"):
            raise AccessError(_("Los destinos requieren permisos de Operación de vivero."))
        self.check_access("write")
        if any(irr.company_id not in self.env.companies for irr in self):
            raise AccessError(_("Seleccione una empresa autorizada."))

    def _lock_nursery_destinations(self):
        nursery = self.filtered("step_nursery_fertigation")
        if not nursery:
            return
        nursery._check_nursery_destination_access()
        self.env.cr.execute("SELECT id FROM step_agriculture_irrigation WHERE id IN %s ORDER BY id FOR UPDATE",
                            (tuple(nursery.ids),))
        nursery.invalidate_recordset(["state"])
        if any(irr.state != "status1" for irr in nursery):
            raise ValidationError(_("Solo se pueden modificar destinos de un fertirriego en borrador."))

    @api.constrains("company_id", "step_nursery_fertigation", "step_nursery_prep_room_id",
                    "estanque_riego_id", "schedule_ids", "litros_mezcla")
    def _check_nursery_preparation(self):
        for irrigation in self:
            room, tank = irrigation.step_nursery_prep_room_id, irrigation.estanque_riego_id
            if not irrigation.step_nursery_fertigation:
                if room:
                    raise ValidationError(_("La sala de preparación corresponde al fertirriego de vivero."))
                continue
            if room or tank or irrigation.schedule_ids or irrigation.litros_mezcla:
                irrigation._check_nursery_destination_access()
            if room:
                room.check_access("read")
                if not room.active or room.usage != "internal" or room.company_id != irrigation.company_id:
                    raise ValidationError(_("Seleccione una sala interna activa de la empresa del riego."))
            if tank:
                tank.check_access("read")
                if tank.company_id != irrigation.company_id:
                    raise ValidationError(_("Seleccione un estanque de la empresa del riego."))
            if not isfinite(irrigation.litros_mezcla) or irrigation.litros_mezcla < 0:
                raise ValidationError(_("Los litros de mezcla no pueden ser negativos ni infinitos."))
            irrigation.schedule_ids._check_nursery_destination()

    def _check_nursery_irrigation_ready(self):
        result = super()._check_nursery_irrigation_ready()
        self._check_nursery_preparation()
        rounding = self.env.ref("uom.product_uom_litre").rounding
        if self.litros_mezcla and float_compare(self.litros_mezcla, self.step_nursery_liters, precision_rounding=rounding):
            raise ValidationError(_("Los litros de mezcla deben coincidir con la suma de litros de las OT."))
        planned = defaultdict(float)
        for row in self.schedule_ids.filtered(lambda line: not line.step_nursery_excluded):
            key = (row.step_nursery_greenhouse_id.id, row.sector_riego_id.id, row.vlvula_id.id)
            planned[key] += row.litros_riego
        if not planned:
            return result
        # A physical water line must belong to exactly one scope. No generated OTs or estimated split.
        applied = defaultdict(float)
        for water in self.water_ids:
            bench = water.step_nursery_bench_id
            sector = bench.step_nursery_irrigation_sector_id
            greenhouse = sector.step_nursery_greenhouse_id
            valve = bench.step_nursery_irrigation_valve_id
            matches = planned.keys() & {
                (greenhouse.id, False, False), (greenhouse.id, sector.id, False),
                (greenhouse.id, sector.id, valve.id),
            }
            if len(matches) != 1:
                raise ValidationError(_(
                    "Cada ubicación de las OT debe corresponder a un único destino. "
                    "Revise si falta una zona o si se incluyó también el invernadero completo."
                ))
            applied[matches.pop()] += water.litros_de_agua
        if applied.keys() != planned.keys() or any(
                float_compare(qty, applied[key], precision_rounding=rounding) for key, qty in planned.items()):
            raise ValidationError(_("Revise los litros por destino. Deben coincidir con los registrados en las OT."))
        return result
