from math import isfinite

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, ValidationError
from odoo.osv import expression
from odoo.tools import float_round


class NurseryIrrigationBalance(models.TransientModel):
    _name = "step.nursery.irrigation.balance"
    _description = "Conciliación de la sala de riego"
    _check_company_auto = True

    company_id = fields.Many2one("res.company", string="Empresa", required=True, readonly=True,
                                 default=lambda self: self.env.company)
    location_id = fields.Many2one("stock.location", string="Ubicación exacta", required=True, check_company=True)
    product_id = fields.Many2one("product.product", string="Insumo BPA", required=True, check_company=True)
    tracking = fields.Selection(related="product_id.tracking", compute_sudo=False)
    lot_id = fields.Many2one("stock.lot", string="Lote o serie", check_company=True)
    uom_id = fields.Many2one(related="product_id.uom_id", string="Unidad del conteo", compute_sudo=False)
    date_from = fields.Datetime(string="Conteo inicial", required=True)
    date_to = fields.Datetime(string="Conteo final", required=True, default=fields.Datetime.now)
    opening_qty = fields.Float(string="Cantidad inicial", required=True, digits="Product Unit of Measure")
    closing_qty = fields.Float(string="Cantidad final", required=True, digits="Product Unit of Measure")
    confirmed = fields.Boolean(string="Confirmo ambos conteos físicos en la unidad indicada")

    incoming_qty = fields.Float(string="Entradas", compute="_compute_balance", digits="Product Unit of Measure")
    outgoing_qty = fields.Float(string="Otras salidas", compute="_compute_balance", digits="Product Unit of Measure")
    applied_qty = fields.Float(string="Aplicaciones registradas", compute="_compute_balance", digits="Product Unit of Measure")
    pending_qty = fields.Float(string="De lo registrado, sin cierre de inventario", compute="_compute_balance",
                               digits="Product Unit of Measure")
    adjustment_in = fields.Float(string="Ajustes de entrada", compute="_compute_balance", digits="Product Unit of Measure")
    adjustment_out = fields.Float(string="Ajustes de salida", compute="_compute_balance", digits="Product Unit of Measure")
    difference = fields.Float(string="Diferencia", compute="_compute_balance", digits="Product Unit of Measure")
    line_ids = fields.Many2many("stock.move.line", string="Movimientos consultados", compute="_compute_balance")

    @api.onchange("product_id")
    def _onchange_product(self):
        self.lot_id = False

    @api.onchange("product_id", "lot_id", "location_id", "date_from", "date_to", "opening_qty", "closing_qty")
    def _reset_confirmation(self):
        self.confirmed = False

    def _check_scope(self):
        if not (self.env.user.has_group("step_nursery_operations.group_nursery_operator")
                and self.env.user.has_group("stock.group_stock_user")):
            raise AccessError(_("La consulta requiere permisos de Operación de vivero e Inventario."))
        company = self.env.company
        location, product, lot = self.location_id, self.product_id, self.lot_id
        for record in (location, product, lot):
            if record:
                record.check_access("read")
        if self.company_id != company or location.company_id != company or location.usage != "internal":
            raise ValidationError(_("Seleccione una ubicación interna de la empresa activa."))
        if not product.is_bpa or not product.is_storable or (product.company_id and product.company_id != company):
            raise ValidationError(_("Seleccione un insumo BPA con control de existencias de la empresa activa."))
        if ((product.tracking != "none") != bool(lot)
                or lot and (lot.product_id != product or lot.company_id != company)):
            raise ValidationError(_("Revise el lote o serie del insumo y su empresa."))
        if not self.date_from or not self.date_to or self.date_from >= self.date_to or self.date_to > fields.Datetime.now():
            raise ValidationError(_("Indique los dos momentos de conteo en orden y sin fechas futuras."))
        if any(not isfinite(qty) or qty < 0 for qty in (self.opening_qty, self.closing_qty)):
            raise ValidationError(_("Los conteos deben ser cantidades finitas y no negativas."))

    def _movement_lines(self):
        self.ensure_one()
        self._check_scope()
        location = self.location_id.id
        scope = [
            ("company_id", "=", self.company_id.id), ("product_id", "=", self.product_id.id),
            ("lot_id", "=", self.lot_id.id), ("quantity", ">", 0),
            "|", ("location_id", "=", location), ("location_dest_id", "=", location),
        ]
        # Use the application time for both picked and posted materials. Closing
        # the MO later must not move the consumption to a second count period.
        irrigation = "move_id.step_nursery_irrigation_id"
        foliar = "move_id.step_nursery_foliar_id"
        method = "move_id.step_nursery_manual_method"
        ordinary = [
            (irrigation, "=", False), (foliar, "=", False), (method, "=", False), ("state", "=", "done"),
            ("date", ">", self.date_from), ("date", "<=", self.date_to),
        ]
        consumed = [
            "|", ("state", "=", "done"), "&", ("state", "not in", ["draft", "cancel", "done"]), ("picked", "=", True),
        ]
        applied = [
            (irrigation + ".company_id", "=", self.company_id.id),
            (irrigation + ".step_nursery_fertigation", "=", True),
            (irrigation + ".state", "in", ["status2", "status3"]),
            (irrigation + ".step_nursery_applied_at", ">", self.date_from),
            (irrigation + ".step_nursery_applied_at", "<=", self.date_to),
        ]
        sprayed = [
            (foliar + ".company_id", "=", self.company_id.id),
            (foliar + ".step_nursery_foliar", "=", True),
            (foliar + ".state", "in", ["status2", "status3", "Contabilizado"]),
            (foliar + ".step_nursery_finished_at", ">", self.date_from),
            (foliar + ".step_nursery_finished_at", "<=", self.date_to),
        ]
        manual = [
            (method, "in", ["irrigation", "pump"]),
            ("move_id.step_nursery_manual_at", ">", self.date_from),
            ("move_id.step_nursery_manual_at", "<=", self.date_to),
        ]
        uses = expression.AND([consumed, expression.OR([applied, sprayed, manual])])
        lines = self.env["stock.move.line"].search(expression.AND([scope, expression.OR([ordinary, uses])]))
        return lines.filtered(lambda line: line.location_id != line.location_dest_id)

    @api.depends("confirmed", "company_id", "location_id", "product_id", "lot_id", "date_from", "date_to",
                 "opening_qty", "closing_qty")
    @api.depends_context("uid", "company")
    def _compute_balance(self):
        for balance in self:
            lines = balance._movement_lines() if balance.confirmed else self.env["stock.move.line"]
            incoming = outgoing = applied = pending = adjust_in = adjust_out = 0.0
            for line in lines:
                qty = line.product_uom_id._compute_quantity(line.quantity, balance.uom_id, round=False)
                entering = line.location_dest_id == balance.location_id
                if line.move_id.is_inventory:
                    if entering:
                        adjust_in += qty
                    else:
                        adjust_out += qty
                elif entering:
                    incoming += qty
                elif (line.move_id.step_nursery_irrigation_id or line.move_id.step_nursery_foliar_id
                      or line.move_id.step_nursery_manual_method):
                    applied += qty
                    if line.state != "done":
                        pending += qty
                else:
                    outgoing += qty
            balance.line_ids = lines
            balance.incoming_qty, balance.outgoing_qty = incoming, outgoing
            balance.applied_qty, balance.pending_qty = applied, pending
            balance.adjustment_in, balance.adjustment_out = adjust_in, adjust_out
            balance.difference = float_round(
                balance.opening_qty + incoming - outgoing - balance.closing_qty - applied,
                precision_rounding=balance.uom_id.rounding,
            ) if balance.confirmed else 0
