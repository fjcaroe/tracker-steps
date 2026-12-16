from odoo import _, api, fields, models
from odoo.exceptions import AccessError


MANAGER = "maintenance.group_equipment_manager"


class StockPicking(models.Model):
    _inherit = "stock.picking"

    def _action_done(self):
        # Desarrollo already captures exactly this value in step_maintenance_stock.
        if hasattr(self.env["stock.move"], "_store_step_maintenance_value"):
            return super()._action_done()
        linked = self.filtered("mining_maintenance_request_id")
        pending = linked.move_ids.filtered(lambda move: move.state not in ("done", "cancel"))
        result = super()._action_done()
        for move in pending.filtered(lambda line: line.state == "done" and not line.scrapped):
            move._store_mining_maintenance_value()
        return result


class StockMove(models.Model):
    _inherit = "stock.move"

    step_maintenance_value = fields.Monetary(
        string="Valor para la OT", currency_field="step_maintenance_currency_id",
        readonly=True, copy=False, groups=MANAGER,
    )
    step_maintenance_currency_id = fields.Many2one(related="company_id.currency_id", groups=MANAGER)

    @api.model_create_multi
    def create(self, vals_list):
        if any("step_maintenance_value" in values for values in vals_list):
            raise AccessError(_("El costo del repuesto se registra al validar el traslado."))
        return super().create(vals_list)

    def write(self, values):
        if "step_maintenance_value" in values and not hasattr(self, "_store_step_maintenance_value"):
            raise AccessError(_("El costo del repuesto se registra al validar el traslado."))
        return super().write(values)

    def _mining_owned_quantity(self):
        self.ensure_one()
        return sum(
            line.product_uom_id._compute_quantity(line.quantity, self.product_id.uom_id, round=False)
            for line in self.move_line_ids
            if not line.owner_id or line.owner_id == self.company_id.partner_id
        )

    def _store_mining_maintenance_value(self):
        self.ensure_one()
        move = self.sudo().with_company(self.company_id)
        request = move.picking_id.mining_maintenance_request_id
        if request.company_id != move.company_id:
            return
        quantity = move._mining_owned_quantity()
        price = move.product_id.standard_price
        if move.picking_id.return_id:
            original = move.origin_returned_move_id
            # An old issue without a snapshot cannot establish a defensible return cost.
            self.env.cr.execute("SELECT step_maintenance_value FROM stock_move WHERE id = %s", (original.id or 0,))
            row = self.env.cr.fetchone()
            original_qty = original._mining_owned_quantity() if original else 0
            if not row or row[0] is None or not original_qty:
                return
            price = -row[0] / original_qty
        value = move.company_id.currency_id.round(quantity * price)
        super(StockMove, move).write({"step_maintenance_value": value})


class StockReturnPicking(models.TransientModel):
    _inherit = "stock.return.picking"

    def _prepare_picking_default_values_based_on(self, picking):
        values = super()._prepare_picking_default_values_based_on(picking)
        if not hasattr(self.env["stock.move"], "_store_step_maintenance_value") and picking.mining_maintenance_request_id:
            values["mining_maintenance_request_id"] = picking.mining_maintenance_request_id.id
            values["picking_type_id"] = picking.picking_type_id.id
            values["location_dest_id"] = picking.location_id.id
        return values
