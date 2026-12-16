from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError

from odoo.addons.step_maintenance_costs.costs import MANAGER


class MaintenanceRequest(models.Model):
    _inherit = "maintenance.request"

    step_maintenance_number = fields.Char(string="Número OT", compute="_compute_step_maintenance_number")
    # Keep the same native picking relationship used in the mining pilot.
    mining_dispatch_ids = fields.One2many(
        "stock.picking", "mining_maintenance_request_id",
        string="Salidas de repuestos", groups="stock.group_stock_user",
    )
    step_spare_cost = fields.Monetary(
        string="Repuestos", currency_field="step_cost_currency_id",
        compute="_compute_step_maintenance_costs", compute_sudo=True, groups=MANAGER,
    )
    step_labor_cost = fields.Monetary(
        string="Operarios", currency_field="step_cost_currency_id",
        compute="_compute_step_maintenance_costs", compute_sudo=True, groups=MANAGER,
    )
    step_other_cost = fields.Monetary(
        string="Otros gastos", currency_field="step_cost_currency_id",
        compute="_compute_step_maintenance_costs", compute_sudo=True, groups=MANAGER,
    )
    step_maintenance_total = fields.Monetary(
        string="Total OT", currency_field="step_cost_currency_id",
        compute="_compute_step_maintenance_costs", compute_sudo=True, groups=MANAGER,
    )

    def _compute_step_maintenance_number(self):
        for request in self:
            request.step_maintenance_number = f"OT-MAN-{request._origin.id:06d}" if request._origin.id else False

    @api.depends("mining_dispatch_ids.move_ids.step_maintenance_value",
                 "step_labor_ids.amount", "step_expense_ids.amount")
    def _compute_step_maintenance_costs(self):
        for request in self:
            request.step_spare_cost = sum(request.mining_dispatch_ids.move_ids.mapped("step_maintenance_value"))
            request.step_labor_cost = sum(request.step_labor_ids.mapped("amount"))
            request.step_other_cost = sum(request.step_expense_ids.mapped("amount"))
            request.step_maintenance_total = request.step_spare_cost + request.step_labor_cost + request.step_other_cost

    def write(self, values):
        if "company_id" in values:
            self.check_access("write")
            for request in self.sudo():
                if request.company_id.id != values["company_id"] and request.mining_dispatch_ids:
                    raise ValidationError(_("No puede cambiar la compañía de una OT con salidas vinculadas."))
        return super().write(values)


class StockPicking(models.Model):
    _inherit = "stock.picking"

    mining_maintenance_request_id = fields.Many2one(
        "maintenance.request", string="OT de mantención", check_company=True,
        index=True, copy=False, ondelete="restrict",
    )
    step_maintenance_number = fields.Char(related="mining_maintenance_request_id.step_maintenance_number")

    @api.constrains("mining_maintenance_request_id", "company_id", "picking_type_id", "location_id", "location_dest_id")
    def _check_step_maintenance_dispatch(self):
        for picking in self.filtered("mining_maintenance_request_id"):
            request = picking.mining_maintenance_request_id
            if not request.company_id or request.company_id != picking.company_id:
                raise ValidationError(_("Seleccione una OT de mantención de la misma compañía."))
            if not request.sudo().equipment_id:
                raise ValidationError(_("Asigne un equipo a la OT de mantención."))
            if (picking.picking_type_code != "internal" or picking.location_id.usage != "internal"
                    or picking.location_dest_id.usage != "internal"):
                raise ValidationError(_("Vincule la OT mediante un traslado interno entre bodega y taller."))

    def write(self, values):
        if "mining_maintenance_request_id" in values:
            target_id = values["mining_maintenance_request_id"]
            locked = self.filtered(lambda picking: picking.state in ("done", "cancel") or picking.return_id)
            if any(picking.mining_maintenance_request_id.id != target_id for picking in locked):
                raise UserError(_("La OT de una salida cerrada o devolución no se puede cambiar."))
        return super().write(values)

    def _create_backorder_picking(self):
        backorder = super()._create_backorder_picking()
        if self.mining_maintenance_request_id:
            backorder.write({
                "mining_maintenance_request_id": self.mining_maintenance_request_id.id,
                "return_id": self.return_id.id,
            })
        return backorder

    def _action_done(self):
        linked = self.filtered("mining_maintenance_request_id")
        linked._check_step_maintenance_dispatch()
        for picking in linked:
            lines = picking.move_line_ids.filtered("picked")
            if any(line.location_id.usage != "internal" or line.location_dest_id.usage != "internal" for line in lines):
                raise ValidationError(_("Todos los repuestos de la OT deben trasladarse entre ubicaciones internas."))
        pending = linked.move_ids.filtered(lambda move: move.state not in ("done", "cancel"))
        result = super()._action_done()
        for move in pending:
            if move.state == "done" and move.picking_id in linked and not move.scrapped:
                move._store_step_maintenance_value()
        return result


class StockMove(models.Model):
    _inherit = "stock.move"

    step_maintenance_value = fields.Monetary(
        string="Valor para la OT", currency_field="step_maintenance_currency_id",
        readonly=True, copy=False, groups=MANAGER,
    )
    step_maintenance_currency_id = fields.Many2one(related="company_id.currency_id", groups=MANAGER)

    @api.model_create_multi
    def create(self, values):
        if any("step_maintenance_value" in vals for vals in values):
            raise UserError(_("El valor de repuestos se registra al validar el traslado."))
        return super().create(values)

    def write(self, values):
        if "step_maintenance_value" in values:
            raise UserError(_("El valor de repuestos se registra al validar el traslado."))
        return super().write(values)

    def _step_owned_quantity(self):
        self.ensure_one()
        return sum(
            line.product_uom_id._compute_quantity(line.quantity, self.product_id.uom_id, round=False)
            for line in self.move_line_ids
            if not line.owner_id or line.owner_id == self.company_id.partner_id
        )

    def _store_step_maintenance_value(self):
        self.ensure_one()
        move = self.sudo().with_company(self.company_id)
        quantity = move._step_owned_quantity()
        original = move.origin_returned_move_id
        price = move.product_id.standard_price
        if move.picking_id.return_id:
            original_quantity = original._step_owned_quantity() if original else 0
            price = -original.step_maintenance_value / original_quantity if original_quantity else 0
        value = move.company_id.currency_id.round(quantity * price)
        super(StockMove, move).write({"step_maintenance_value": value})


class StockReturnPicking(models.TransientModel):
    _inherit = "stock.return.picking"

    def _prepare_picking_default_values_based_on(self, picking):
        values = super()._prepare_picking_default_values_based_on(picking)
        if picking.mining_maintenance_request_id:
            values["mining_maintenance_request_id"] = picking.mining_maintenance_request_id.id
            values["picking_type_id"] = picking.picking_type_id.id
            values["location_dest_id"] = picking.location_id.id
        return values
