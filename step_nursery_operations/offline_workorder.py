from hashlib import sha256
import json
from math import isfinite

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError
from odoo.tools import float_compare


def _number(value, lower, upper):
    if type(value) not in (int, float) or not lower < value <= upper or not isfinite(value):
        raise ValidationError(_("Revise la cantidad o el tiempo de la captura."))
    return value


class NurseryWorkorder(models.Model):
    _inherit = "mrp.workorder"

    def _step_offline_components(self):
        self.ensure_one()
        return self.move_raw_ids.filtered(lambda move: move.state not in ("done", "cancel")
                                          and not move.picked)

    def _step_offline_data(self):
        self.ensure_one()
        output = self.step_nursery_output_product_id
        return {
            "id": self.id,
            "name": f"{self.step_nursery_reference} · {self.name}",
            "assigned_to_me": self.env.user in self.employee_assigned_ids.sudo().user_id,
            "output": {"id": output.id, "name": output.display_name, "unit": output.uom_id.name} if output else None,
            "components": [{
                "id": move.id, "name": move.product_id.display_name, "unit": move.product_uom.name,
                "planned": move.product_uom_qty, "quantity": move.quantity,
                "revision": fields.Datetime.to_string(move.write_date),
                "fixed": move.has_tracking != "none" or bool(move._step_seed_custody()),
            } for move in self._step_offline_components() if
                (move.has_tracking == "none" and not move._step_seed_custody()) or move.quantity > 0],
        }

    def _step_offline_time(self, payload):
        self.ensure_one()
        if "employee_id" not in self.env["mrp.workcenter.productivity"]._fields:
            raise ValidationError(_("El seguimiento por trabajador no está disponible en esta base."))
        employee = self.env["hr.employee.public"].search([
            ("id", "=", payload.get("employee")), ("company_id", "=", self.company_id.id),
        ], limit=1)
        loss = self.env["mrp.workcenter.productivity.loss"].search([
            ("id", "=", payload.get("loss")),
        ], limit=1)
        start = fields.Datetime.to_datetime(payload.get("start"))
        end = fields.Datetime.to_datetime(payload.get("end"))
        shift = payload.get("shift")
        if (not employee or not loss or type(shift) is not int or not 1 <= shift <= 999
                or not start or not end or not 0 < (end - start).total_seconds() <= 86400):
            raise ValidationError(_("Revise trabajador, productividad, turno y horario de la OT."))
        tray = self.env["product.product"].browse()
        quantity = payload.get("tray_quantity", 0)
        if payload.get("tray"):
            tray = self.env["product.product"].search([
                ("id", "=", payload["tray"]), ("step_nursery_returnable_tray", "=", True),
                ("company_id", "in", [False, self.company_id.id]),
            ], limit=1)
            _number(quantity, 0, 1000000000)
        if bool(quantity) != bool(tray):
            raise ValidationError(_("Indique el producto de bandejas y su cantidad."))
        seeds = payload.get("seeds_used", 0)
        if type(seeds) is not int or not 0 <= seeds <= 1000000000:
            raise ValidationError(_("Revise el número de semillas utilizadas en la jornada."))
        return self.env["mrp.workcenter.productivity"].create({
            "workorder_id": self.id, "workcenter_id": self.workcenter_id.id, "employee_id": employee.id,
            "user_id": self.env.uid, "loss_id": loss.id, "date_start": start, "date_end": end,
            "step_nursery_shift_number": shift, "step_nursery_daily_seeds_used": seeds, "step_nursery_tray_product_id": tray.id,
            "step_nursery_tray_qty": quantity,
        })

    def _step_offline_consume(self, payload):
        self.ensure_one()
        move = self._step_offline_components().filtered(lambda line: line.id == payload.get("move"))
        if not move:
            raise ValidationError(_("El componente ya no está pendiente en esta OT."))
        move.check_access("write")
        self.env.cr.execute("SELECT id FROM stock_move WHERE id = %s FOR UPDATE", [move.id])
        move.invalidate_recordset()
        quantity = _number(payload.get("quantity"), 0, 1000000000)
        rounding = move.product_uom.rounding
        if (move.picked or move.state in ("done", "cancel")
                or fields.Datetime.to_string(move.write_date) != payload.get("revision")
                or float_compare(move.quantity, payload.get("previous"), precision_rounding=rounding)):
            raise ValidationError(_("El componente cambió en Odoo. Revise la captura antes de volver a ingresarla."))
        if float_compare(quantity, 0, precision_rounding=rounding) <= 0:
            raise ValidationError(_("Indique una cantidad positiva según la unidad del componente."))
        if move.has_tracking != "none" or move._step_seed_custody():
            if (float_compare(quantity, move.quantity, precision_rounding=rounding)
                    or any(not line.lot_id for line in move.move_line_ids.filtered("quantity")
                           if move.has_tracking != "none")):
                raise ValidationError(_("Confirme el lote y la cantidad reservada en Odoo antes de registrar este consumo."))
        else:
            move.quantity = quantity
        move.picked = True
        return move


class NurseryOfflineWorkorderEvent(models.Model):
    _inherit = "step.nursery.event"

    kind = fields.Selection(selection_add=[("workorder_capture", "Captura móvil de OT")],
                            ondelete={"workorder_capture": "cascade"})
    offline_fingerprint = fields.Char(readonly=True, copy=False)
    offline_time_id = fields.Many2one("mrp.workcenter.productivity", readonly=True, copy=False)
    offline_component_id = fields.Many2one("stock.move", readonly=True, copy=False, check_company=True)

    @api.model
    def _ingest_offline_workorder(self, payload, event_key):
        try:
            data = payload["detail"]
            if not isinstance(data, dict):
                raise ValueError
            workorder_id, order_id = payload["workorder_id"], payload["order_id"]
            if type(workorder_id) is not int or type(order_id) is not int:
                raise ValueError
            performed = fields.Datetime.to_datetime(payload["performed_at"])
            if not performed:
                raise ValueError
            kind = payload["kind"]
            fingerprint = sha256(json.dumps([workorder_id, order_id, payload["performed_at"], kind, data],
                                            sort_keys=True, allow_nan=False).encode()).hexdigest()
            prior = self.search([("company_id", "=", self.env.company.id), ("operator_id", "=", self.env.uid),
                                 ("offline_key", "=", event_key)], limit=1)
            if prior:
                if prior.offline_fingerprint != fingerprint:
                    raise ValidationError(_("El identificador offline ya corresponde a otra captura."))
                return prior
            order = self.env["mrp.workorder"].search([
                ("id", "=", workorder_id), ("production_id", "=", order_id),
                ("company_id", "=", self.env.company.id),
            ], limit=1)
            if not order or not order.step_is_nursery_manufacturing:
                raise ValidationError(_("Seleccione una OT de la orden de siembra descargada."))
            order.check_access("write")
            production = order.production_id
            production.check_access("write")
            self.env.cr.execute("SELECT id FROM mrp_production WHERE id = %s FOR UPDATE", [production.id])
            self.env.cr.execute("SELECT id FROM mrp_workorder WHERE id = %s FOR UPDATE", [order.id])
            order.invalidate_recordset()
            production.invalidate_recordset()
            if order.state in ("done", "cancel") or production.state in ("draft", "done", "cancel"):
                raise ValidationError(_("La OT o su orden de fabricación no admite más registros."))
            order._check_nursery_approval()
            values = {
                "production_id": production.id, "workorder_id": order.id, "performed_at": performed,
                "offline_key": event_key, "offline_fingerprint": fingerprint, "kind": "workorder_capture",
            }
            if kind == "workorder_time":
                time = order._step_offline_time(data)
                values.update(offline_time_id=time.id, note=_("Seguimiento de tiempo"))
            elif kind == "workorder_output":
                product = order._step_nursery_output_product()
                if product.id != data.get("product"):
                    raise ValidationError(_("El producto obtenido cambió. Revise la receta y descargue las órdenes."))
                shift = data.get("shift")
                if type(shift) is not int or not 1 <= shift <= 999:
                    raise ValidationError(_("Indique un turno de producción válido."))
                values.update(kind="stage_output", quantity=_number(data.get("quantity"), 0, 1000000000),
                              step_nursery_output_shift=shift,
                              step_nursery_output_hours=_number(data.get("hours"), 0, 24))
            elif kind == "workorder_component":
                _number(data.get("previous"), -1, 1000000000)
                move = order._step_offline_consume(data)
                values.update(offline_component_id=move.id, material_id=move.product_id.id,
                              quantity=move.quantity, uom_id=move.product_uom.id, note=_("Consumo registrado"))
            return self.create(values)
        except (KeyError, TypeError, ValueError, OverflowError) as error:
            raise ValidationError(_("Revise los datos de la captura de la OT.")) from error
