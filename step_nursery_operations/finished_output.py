from math import isfinite

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import float_compare

from .workorder_costs import _VALUATION


class NurseryFinishedProduction(models.Model):
    _inherit = "mrp.production"

    step_nursery_final_workorder_id = fields.Many2one(
        "mrp.workorder", string="Última etapa", compute="_compute_nursery_final_stage",
    )
    step_nursery_finished_output_ids = fields.One2many(
        "step.nursery.event", "production_id", string="Producción diaria de producto terminado",
        domain=[("kind", "=", "finished_output")], copy=False,
    )
    step_nursery_finished_recorded_qty = fields.Float(
        string="Total registrado", digits="Product Unit of Measure", compute="_compute_nursery_finished_recorded",
    )

    @api.depends("workorder_ids.operation_id.sequence", "workorder_ids.state")
    def _compute_nursery_final_stage(self):
        for production in self:
            production.step_nursery_final_workorder_id = production.workorder_ids.filtered(
                lambda order: order.state != "cancel").sorted(lambda order: (order.operation_id.sequence, order.id))[-1:]

    @api.depends("step_nursery_finished_output_ids.quantity", "step_nursery_finished_output_ids.uom_id",
                 "product_uom_id")
    def _compute_nursery_finished_recorded(self):
        for production in self:
            production.step_nursery_finished_recorded_qty = sum(
                line.uom_id._compute_quantity(line.quantity, production.product_uom_id, round=False)
                for line in production.step_nursery_finished_output_ids
            )

    def _post_inventory(self, cancel_backorder=False):
        registered = self.filtered(lambda mo: mo.step_is_nursery_manufacturing and mo.step_nursery_finished_output_ids
                                 and mo.state not in ("done", "cancel"))
        for production in registered:
            if float_compare(production.qty_producing, production.step_nursery_finished_recorded_qty,
                             precision_rounding=production.product_uom_id.rounding):
                raise UserError(_("La cantidad a ingresar debe coincidir con el registro de producción diaria."))
            orders = production.workorder_ids.filtered(lambda order: order.state != "cancel")
            missing = orders.time_ids.sudo().filtered(
                lambda time: time.employee_id and time.date_end and not time.step_nursery_contract_found
            )
            if missing:
                raise UserError(_("Revise el contrato vigente de los trabajadores de la OT antes de costear la fabricación."))
            last = production.step_nursery_final_workorder_id
            if not last and production.step_nursery_unassigned_overhead:
                raise UserError(_("Asocie una etapa de fabricación para valorizar el reparto de costos."))
            for order in orders:
                conversion = (
                    order.step_nursery_personnel_cost + order.step_nursery_machine_cost
                    + order.step_nursery_other_cost + order.step_nursery_allocated_cost
                )
                if order == last:
                    conversion += production.step_nursery_unassigned_overhead
                order.with_context(nursery_valuation_write=_VALUATION).write({
                    "step_nursery_valuation_conversion_cost": conversion, "step_nursery_valuation_ready": True,
                })
        return super(NurseryFinishedProduction, self.with_context(nursery_registered_valuation=True))._post_inventory(
            cancel_backorder=cancel_backorder
        )

    def action_nursery_register_finished(self):
        self.ensure_one()
        self.check_access("write")
        self.env.cr.execute("SELECT id FROM mrp_production WHERE id = %s FOR UPDATE", (self.id,))
        self.invalidate_recordset()
        if not self.step_is_nursery_manufacturing or self.state in ("draft", "done", "cancel"):
            raise UserError(_("Confirme una fabricación de vivero abierta."))
        quantity = self.step_nursery_finished_recorded_qty
        if float_compare(quantity, 0, precision_rounding=self.product_uom_id.rounding) <= 0:
            raise UserError(_("Registre primero la producción diaria de producto terminado."))
        self.move_raw_ids.filtered(
            lambda move: move.picked and move.state not in ("done", "cancel")
        ).manual_consumption = True
        self.qty_producing = quantity
        self._set_qty_producing()
        return self.button_mark_done()


class NurseryFinishedWorkorder(models.Model):
    _inherit = "mrp.workorder"

    step_nursery_is_final_stage = fields.Boolean(compute="_compute_nursery_is_final_stage")
    step_nursery_finished_output_ids = fields.One2many(
        "step.nursery.event", "workorder_id", string="Producción diaria de producto terminado",
        domain=[("kind", "=", "finished_output")], copy=False,
    )

    @api.depends("production_id.step_nursery_final_workorder_id")
    def _compute_nursery_is_final_stage(self):
        for order in self:
            order.step_nursery_is_final_stage = order == order.production_id.step_nursery_final_workorder_id


class NurseryFinishedEvent(models.Model):
    _inherit = "step.nursery.event"

    kind = fields.Selection(selection_add=[("finished_output", "Producción terminada")],
                            ondelete={"finished_output": "cascade"})

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get("kind", self.env.context.get("default_kind")) != "finished_output":
                continue
            order = self.env["mrp.workorder"].browse(vals.get("workorder_id")).exists()
            production = order.production_id or self.env["mrp.production"].browse(vals.get("production_id")).exists()
            if not production:
                raise ValidationError(_("Registre la producción desde la MO o última OT."))
            production.check_access("write")
            order = order or production.step_nursery_final_workorder_id
            if order != production.step_nursery_final_workorder_id:
                raise ValidationError(_("Registre el producto terminado en la última etapa."))
            vals.update({
                "kind": "finished_output", "production_id": production.id, "workorder_id": order.id,
                "material_id": production.product_id.id, "uom_id": production.product_uom_id.id,
            })
        events = super().create(vals_list)
        events.filtered(lambda line: line.kind == "finished_output")._check_finished_output()
        return events

    def write(self, vals):
        events = self.filtered(lambda line: line.kind == "finished_output")
        if vals.get("kind") == "finished_output" or events and {
            "kind", "production_id", "workorder_id", "material_id", "uom_id",
        } & vals.keys():
            raise ValidationError(_("El producto, su unidad y la fabricación quedan fijados al registrar la producción."))
        events._check_finished_output()
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_finished_output(self):
        self.filtered(lambda line: line.kind == "finished_output")._check_finished_output()

    @api.constrains("kind", "quantity", "step_nursery_output_hours", "step_nursery_output_shift")
    def _validate_finished_output(self):
        self.filtered(lambda line: line.kind == "finished_output")._check_finished_output()

    def _check_finished_output(self):
        for line in self:
            production = line.production_id
            production.check_access("write")
            if not production.step_is_nursery_manufacturing or production.state in ("done", "cancel"):
                raise ValidationError(_("La producción de una fabricación cerrada no se puede modificar."))
            if not isfinite(line.quantity) or float_compare(line.quantity, 0, precision_rounding=line.uom_id.rounding) <= 0:
                raise ValidationError(_("Registre una cantidad positiva de producto terminado."))
            if line.step_nursery_output_hours < 0 or line.step_nursery_output_shift < 0:
                raise ValidationError(_("Horas y turno deben ser no negativos."))
