from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.osv import expression
from odoo.tools import float_compare


class NurseryGenericOrder(models.Model):
    _inherit = "sale.order"

    step_nursery_generic_order = fields.Boolean(string="Producción genérica", copy=False)
    step_nursery_market_id = fields.Many2one("step.fruit.market", string="Mercado de vivero", ondelete="restrict")
    step_nursery_company = fields.Boolean(related="company_id.step_nursery_company")

    @api.onchange("partner_id")
    def _onchange_nursery_market(self):
        if self.company_id.step_nursery_company:
            self.step_nursery_market_id = self.partner_id.step_export_market_id

    @api.constrains("step_nursery_generic_order", "company_id", "partner_id", "step_nursery_market_id", "state")
    def _check_generic_sale(self):
        for order in self.filtered("step_nursery_generic_order"):
            if not order.company_id.step_nursery_company:
                raise ValidationError(_("La producción genérica corresponde a una empresa de vivero."))
            if order.state == "sale":
                if not order.step_nursery_market_id or not order.partner_id.step_export_generic_receiver:
                    raise ValidationError(_("Seleccione un cliente genérico y su mercado antes de confirmar."))
                order.order_line._check_generic_line()
        for order in self.filtered(lambda order: not order.step_nursery_generic_order and order.company_id.step_nursery_company):
            allocations = order.order_line.move_ids.filtered(lambda move: move.state != "cancel").move_line_ids.filtered("step_nursery_generic_production_id")
            markets = allocations.step_nursery_generic_production_id.step_nursery_generic_market_id
            if markets and (len(markets) != 1 or markets != (order.step_nursery_market_id or order.partner_id.step_export_market_id)):
                raise ValidationError(_("El pedido tiene lotes genéricos reservados para otro mercado."))

    def action_confirm(self):
        for order in self.filtered(lambda order: order.company_id.step_nursery_company and not order.step_nursery_market_id):
            order.step_nursery_market_id = order.partner_id.step_export_market_id
        return super().action_confirm()

    def write(self, vals):
        if {"step_nursery_generic_order", "step_nursery_market_id", "partner_id"} & vals.keys():
            for order in self.filtered(lambda order: order.step_nursery_generic_order and order.state == "sale"):
                protected = {"step_nursery_generic_order": order.step_nursery_generic_order,
                             "step_nursery_market_id": order.step_nursery_market_id.id,
                             "partner_id": order.partner_id.id}
                if any(key in vals and vals[key] != value for key, value in protected.items()):
                    raise UserError(_("El pedido genérico confirmado conserva su cliente y mercado."))
            if vals.get("step_nursery_generic_order") and self.filtered(lambda order: order.state == "sale" and not order.step_nursery_generic_order):
                raise UserError(_("Marque la producción genérica antes de confirmar el pedido."))
        return super().write(vals)

    @api.depends("state", "order_line.invoice_status", "step_nursery_generic_order")
    def _compute_invoice_status(self):
        super()._compute_invoice_status()
        self.filtered("step_nursery_generic_order").invoice_status = "no"

    def _get_invoiceable_lines(self, final=False):
        if self.step_nursery_generic_order:
            return self.env["sale.order.line"]
        return super()._get_invoiceable_lines(final=final)


class NurseryGenericSaleLine(models.Model):
    _inherit = "sale.order.line"

    step_nursery_use_generic_stock = fields.Boolean(string="Abastecer desde producción genérica", copy=False,
        help="El pedido se abastece desde existencias. Permite proponer lotes genéricos y fabricar solo el saldo pendiente.")
    step_nursery_generic_allocated_qty = fields.Float(
        string="Asignado de producción genérica", digits="Product Unit of Measure",
        compute="_compute_generic_allocated_qty", store=True)

    @api.depends("move_ids.state", "move_ids.move_line_ids.quantity", "move_ids.move_line_ids.product_uom_id",
                 "move_ids.move_line_ids.lot_id.step_nursery_generic_production_id", "product_uom", "order_id.step_nursery_generic_order")
    def _compute_generic_allocated_qty(self):
        for line in self:
            moves = line.move_ids.filtered(lambda move: move.state != "cancel" and not move.origin_returned_move_id
                                         and move.location_dest_id.usage == "customer")
            if line.order_id.step_nursery_generic_order:
                line.step_nursery_generic_allocated_qty = 0
                continue
            allocated = moves.move_line_ids.filtered("step_nursery_generic_production_id")
            line.step_nursery_generic_allocated_qty = sum(
                item.product_uom_id._compute_quantity(item.quantity, line.product_uom, round=False)
                for item in allocated)

    @api.constrains("product_id", "price_unit", "order_id", "state")
    def _check_generic_line(self):
        for line in self.filtered(lambda line: line.order_id.step_nursery_generic_order and not line.display_type
                                  and line.order_id.state == "sale"):
            if not line.product_id.is_storable or line.product_id.tracking != "lot":
                raise ValidationError(_("Producción genérica: configure el producto %(product)s como almacenable y con seguimiento por lotes en su ficha de Inventario.", product=line.product_id.display_name))
            if line.price_unit:
                raise ValidationError(_("Producción genérica: el precio unitario de %(product)s debe ser 0. Si desea vender con precio, desmarque Producción genérica en el pedido.", product=line.product_id.display_name))
            if line.step_nursery_delivery_ids:
                raise ValidationError(_("Producción genérica: elimine las entregas comerciales programadas de %(product)s o desmarque Producción genérica en el pedido.", product=line.product_id.display_name))

    @api.constrains("step_nursery_use_generic_stock", "product_id", "order_id", "state")
    def _check_generic_stock_route(self):
        for line in self.filtered("step_nursery_use_generic_stock"):
            order = line.order_id
            product = line.product_id
            if order.step_nursery_generic_order:
                raise ValidationError(_(
                    "La línea %(product)s tiene marcada la opción Abastecer desde producción genérica, "
                    "pero el pedido también tiene marcada Producción genérica. Para fabricar stock genérico, "
                    "desmarque Abastecer desde producción genérica en la línea y deje su precio unitario en 0. "
                    "Para una venta comercial que consuma stock genérico, desmarque Producción genérica en el pedido.",
                    product=product.display_name))
            if not order.company_id.step_nursery_company:
                raise ValidationError(_("Abastecer desde producción genérica solo está disponible para empresas de vivero. Desmarque la opción en la línea %(product)s.", product=product.display_name))
            if not product.is_storable or product.tracking != "lot":
                raise ValidationError(_("Abastecer desde producción genérica: configure %(product)s como almacenable y con seguimiento por lotes en su ficha de Inventario, o desmarque la opción en la línea.", product=product.display_name))
            if order.warehouse_id.delivery_steps != "ship_only":
                raise ValidationError(_("Abastecer desde producción genérica: el almacén %(warehouse)s debe tener entregas directas en un paso (Inventario → Configuración → Almacenes). Seleccione un almacén compatible o desmarque la opción en %(product)s.", warehouse=order.warehouse_id.display_name, product=product.display_name))
            if order.state == "sale" and not (order.step_nursery_market_id or order.partner_id.step_export_market_id):
                raise ValidationError(_("Indique el mercado del pedido para consumir producción genérica."))

    def write(self, vals):
        if "step_nursery_use_generic_stock" in vals and self.filtered(lambda line: line.state == "sale"
                and line.step_nursery_use_generic_stock != vals["step_nursery_use_generic_stock"]):
            raise UserError(_("Defina el abastecimiento genérico antes de confirmar el pedido."))
        return super().write(vals)

    def _prepare_procurement_values(self, group_id=False):
        values = super()._prepare_procurement_values(group_id=group_id)
        if self.step_nursery_use_generic_stock:
            self._check_generic_stock_route()
            values["route_ids"] = self.order_id.warehouse_id.delivery_route_id
        return values

    def _action_launch_stock_rule(self, previous_product_uom_qty=False):
        ordinary = self.filtered(lambda line: not line.order_id.step_nursery_generic_order)
        return super(NurseryGenericSaleLine, ordinary)._action_launch_stock_rule(previous_product_uom_qty)


class NurseryGenericLot(models.Model):
    _inherit = "stock.lot"

    step_nursery_generic_production_id = fields.Many2one("mrp.production", string="Fabricación genérica de origen", readonly=True,
                                                        copy=False, check_company=True, ondelete="restrict")


class NurseryGenericStockMove(models.Model):
    _inherit = "stock.move"

    def _action_assign(self, force_qty=False):
        sales = self.filtered(lambda move: move.company_id.step_nursery_company and move.sale_line_id
                              and not move.sale_line_id.order_id.step_nursery_generic_order and not move.move_orig_ids)
        ordinary = self - sales
        result = super(NurseryGenericStockMove, ordinary)._action_assign(force_qty=force_qty) if ordinary else None
        if sales:
            scoped = sales.with_context(step_nursery_generic_manual_reservation=True)
            result = super(NurseryGenericStockMove, scoped)._action_assign(force_qty=force_qty)
        return result


class NurseryGenericQuant(models.Model):
    _inherit = "stock.quant"

    def _get_gather_domain(self, product_id, location_id, lot_id=None, package_id=None, owner_id=None, strict=False):
        domain = super()._get_gather_domain(product_id, location_id, lot_id=lot_id, package_id=package_id, owner_id=owner_id, strict=strict)
        if self.env.context.get("step_nursery_generic_manual_reservation") and not lot_id and not strict:
            domain = expression.AND([domain, [("lot_id.step_nursery_generic_production_id", "=", False)]])
        return domain


class NurseryGenericMoveLine(models.Model):
    _inherit = "stock.move.line"

    step_nursery_generic_production_id = fields.Many2one(related="lot_id.step_nursery_generic_production_id", string="Fabricación genérica")

    @api.constrains("lot_id", "move_id")
    def _check_generic_lot_market(self):
        for line in self.filtered(lambda item: item.step_nursery_generic_production_id and item.move_id.sale_line_id):
            sale = line.move_id.sale_line_id.order_id
            production = line.step_nursery_generic_production_id
            source = production.sale_line_id.order_id
            if sale != source and (sale.step_nursery_generic_order or
                                   (sale.step_nursery_market_id or sale.partner_id.step_export_market_id) != production.step_nursery_generic_market_id):
                raise ValidationError(_("El lote genérico pertenece a un mercado diferente del pedido."))


class NurseryGenericProduction(models.Model):
    _inherit = "mrp.production"

    step_nursery_generic_order = fields.Boolean(
        string="Producción genérica", compute="_compute_nursery_generic_source", compute_sudo=True)
    step_nursery_generic_market_id = fields.Many2one("step.fruit.market", string="Mercado de producción genérica", compute="_compute_nursery_generic_source", compute_sudo=True)

    @api.depends("sale_line_id.order_id.step_nursery_generic_order", "sale_line_id.order_id.step_nursery_market_id",
                 "step_nursery_plan_ids.program_line_id.program_id.generic", "step_nursery_plan_ids.program_line_id.program_id.market_id")
    def _compute_nursery_generic_source(self):
        for production in self:
            sale = production.sale_line_id.order_id
            programs = production.step_nursery_plan_ids.program_line_id.program_id.filtered("generic")
            production.step_nursery_generic_order = bool(sale.step_nursery_generic_order or programs)
            markets = programs.market_id | sale.step_nursery_market_id if sale.step_nursery_generic_order else programs.market_id
            production.step_nursery_generic_market_id = markets if len(markets) == 1 else False

    def _post_inventory(self, cancel_backorder=False):
        for production in self.filtered("step_nursery_generic_order"):
            lots = production.lot_producing_id | production.move_finished_ids.filtered(
                lambda move: move.product_id == production.product_id).move_line_ids.lot_id
            if lots.filtered(lambda lot: lot.step_nursery_generic_production_id and lot.step_nursery_generic_production_id != production):
                raise UserError(_("Use un lote propio para cada orden genérica."))
            lots.write({"step_nursery_generic_production_id": production.id})
        return super()._post_inventory(cancel_backorder=cancel_backorder)

    def action_nursery_generic_allocate(self):
        self.ensure_one()
        self.check_access("read")
        if not self.step_nursery_generic_order or self.state != "done":
            raise UserError(_("Complete una fabricación genérica y registre su lote antes de asignarla."))
        return {"type": "ir.actions.act_window", "res_model": "step.nursery.generic.allocation",
                "view_mode": "form", "target": "new", "name": _("Asignar producción genérica"),
                "context": {"default_production_id": self.id, "default_lot_id": self.lot_producing_id.id}}


class NurseryGenericAllocation(models.TransientModel):
    _name = "step.nursery.generic.allocation"
    _description = "Propuesta de asignación de un lote genérico"

    production_id = fields.Many2one("mrp.production", required=True, readonly=True)
    lot_id = fields.Many2one("stock.lot", string="Lote disponible", required=True)
    eligible_lot_ids = fields.Many2many("stock.lot", compute="_compute_eligible_lots")
    uom_id = fields.Many2one(related="production_id.product_id.uom_id")
    market_id = fields.Many2one(related="production_id.step_nursery_generic_market_id")
    available_qty = fields.Float(string="Saldo libre del lote", readonly=True, digits="Product Unit of Measure")
    line_ids = fields.One2many("step.nursery.generic.allocation.line", "wizard_id")

    @api.depends("production_id", "production_id.move_finished_ids.move_line_ids.lot_id")
    def _compute_eligible_lots(self):
        for wizard in self:
            production = wizard.production_id
            finished = production.move_finished_ids.filtered(lambda move: move.state == "done" and move.product_id == production.product_id)
            wizard.eligible_lot_ids = finished.move_line_ids.lot_id

    def _check_allocation(self):
        self.ensure_one()
        production = self.production_id
        if (production.company_id != self.env.company or not production.step_nursery_generic_order or production.state != "done"
                or not production.step_nursery_generic_market_id or self.lot_id not in self.eligible_lot_ids
                or not self.env.user.has_group("step_nursery_operations.group_nursery_operator")
                or not self.env.user.has_group("stock.group_stock_user")):
            raise AccessError(_("Seleccione una fabricación genérica terminada, con lote y mercado autorizados."))
        production.check_access("read")
        self.lot_id.check_access("read")
        if self.env["mrp.production"].search_count([
            ("id", "!=", production.id), ("company_id", "=", production.company_id.id),
            ("state", "=", "done"), ("product_id", "=", production.product_id.id),
            ("move_finished_ids.move_line_ids.lot_id", "=", self.lot_id.id),
        ]):
            raise UserError(_("Este lote tiene más de una fabricación de origen. Separe las partidas para asignar su saldo."))

    def _quants(self):
        return self.env["stock.quant"].search([
            ("company_id", "=", self.production_id.company_id.id), ("product_id", "=", self.production_id.product_id.id),
            ("lot_id", "=", self.lot_id.id), ("owner_id", "=", False), ("location_id.usage", "=", "internal"),
        ], order="id")

    def _target_moves(self):
        production = self.production_id
        moves = self.env["stock.move"].search([
            ("company_id", "=", production.company_id.id), ("product_id", "=", production.product_id.id),
            ("state", "not in", ["draft", "done", "cancel"]), ("location_id.usage", "=", "internal"),
            ("location_dest_id.usage", "=", "customer"), ("sale_line_id.order_id.state", "=", "sale"),
            ("sale_line_id.order_id.step_nursery_generic_order", "=", False),
            ("sale_line_id.order_id.partner_id.step_export_generic_receiver", "=", False),
            ("procure_method", "=", "make_to_stock"), ("origin_returned_move_id", "=", False),
        ])
        market = self.market_id
        moves = moves.filtered(lambda move: (move.sale_line_id.order_id.step_nursery_market_id
                                             or move.sale_line_id.order_id.partner_id.step_export_market_id) == market
                               and not move.move_orig_ids.filtered(lambda origin: origin.state != "cancel")
                               and not move.picked)
        lines_with_manufacturing = self.env["mrp.production"].search([
            ("company_id", "=", production.company_id.id), ("sale_line_id", "in", moves.sale_line_id.ids),
            ("state", "!=", "cancel"),
        ]).sale_line_id
        reserved_plans = self.env["step.nursery.plan"].search([
            ("sale_line_id", "in", moves.sale_line_id.ids), "|", ("production_id", "!=", False), ("slot_ids", "!=", False),
        ]).sale_line_id
        return moves.filtered(lambda move: move.sale_line_id not in lines_with_manufacturing | reserved_plans)

    def _proposal(self):
        self._check_allocation()
        uom = self.uom_id
        quants = self._quants()
        free = {quant.id: max(0, quant.quantity - quant.reserved_quantity) for quant in quants}
        balance = sum(free.values())
        values = []
        targets = self._target_moves().sorted(lambda move: (move.date_deadline or move.sale_line_id.order_id.commitment_date or move.date, move.id))
        for move in targets:
            needed = move.product_uom._compute_quantity(max(0, move.product_uom_qty - move.quantity), uom, round=False)
            proposed = 0.0
            candidates = quants.filtered(lambda quant: quant.location_id.parent_path.startswith(move.location_id.parent_path))
            for quant in candidates:
                available = min(needed - proposed, free[quant.id])
                proposed += available
                free[quant.id] -= available
            if float_compare(proposed, 0, precision_rounding=uom.rounding) > 0:
                values.append({"wizard_id": self.id, "move_id": move.id, "quantity": proposed, "proposed_qty": proposed})
        return balance, values

    def action_propose(self):
        self.ensure_one()
        self.available_qty, values = self._proposal()
        self.line_ids.unlink()
        self.env["step.nursery.generic.allocation.line"].create(values)
        return {"type": "ir.actions.act_window", "res_model": self._name, "res_id": self.id,
                "view_mode": "form", "target": "new", "name": _("Asignar producción genérica")}

    def action_confirm(self):
        self.ensure_one()
        self._check_allocation()
        chosen = self.line_ids.filtered(lambda row: row.quantity > 0)
        if not chosen:
            raise UserError(_("Indique al menos una cantidad para asignar."))
        moves = chosen.move_id
        moves.check_access("write")
        self.env.cr.execute("SELECT id FROM mrp_production WHERE id = %s FOR UPDATE", (self.production_id.id,))
        self.env.cr.execute("SELECT id FROM stock_move WHERE id IN %s ORDER BY id FOR UPDATE", (tuple(moves.ids),))
        quants = self._quants()
        if quants:
            self.env.cr.execute("SELECT id FROM stock_quant WHERE id IN %s ORDER BY id FOR UPDATE", (tuple(quants.ids),))
        moves.invalidate_recordset()
        quants.invalidate_recordset()
        targets = self._target_moves()
        uom = self.uom_id
        if len(chosen) != len(moves):
            raise UserError(_("Cada movimiento debe aparecer una sola vez en la propuesta."))
        for row in chosen.sorted(lambda item: (item.move_id.date_deadline or item.move_id.date, item.id)):
            move = row.move_id
            need = move.product_uom._compute_quantity(max(0, move.product_uom_qty - move.quantity), uom, round=False)
            if (move not in targets or float_compare(row.quantity, row.proposed_qty, precision_rounding=uom.rounding) > 0
                    or float_compare(row.quantity, need, precision_rounding=uom.rounding) > 0):
                raise UserError(_("Las necesidades o el pedido cambiaron. Vuelva a generar la propuesta."))
            remaining = row.quantity
            for quant in quants.filtered(lambda item: item.location_id.parent_path.startswith(move.location_id.parent_path)):
                quant.invalidate_recordset(["quantity", "reserved_quantity"])
                amount = min(remaining, max(0, quant.quantity - quant.reserved_quantity))
                if float_compare(amount, 0, precision_rounding=uom.rounding) <= 0:
                    continue
                reserved = move._update_reserved_quantity(amount, quant.location_id, lot_id=self.lot_id,
                                                          package_id=quant.package_id, owner_id=quant.owner_id, strict=True)
                remaining -= reserved
            if float_compare(remaining, 0, precision_rounding=uom.rounding) > 0:
                raise UserError(_("El saldo cambió durante la asignación. Vuelva a generar la propuesta."))
            move._recompute_state()
            move.invalidate_recordset(["quantity"])
        return {"type": "ir.actions.act_window_close"}


class NurseryGenericAllocationLine(models.TransientModel):
    _name = "step.nursery.generic.allocation.line"
    _description = "Distribución propuesta por pedido"

    wizard_id = fields.Many2one("step.nursery.generic.allocation", required=True, ondelete="cascade")
    move_id = fields.Many2one("stock.move", required=True, readonly=True)
    sale_id = fields.Many2one(related="move_id.sale_line_id.order_id")
    partner_id = fields.Many2one(related="sale_id.partner_id")
    delivery_at = fields.Datetime(related="move_id.date_deadline")
    proposed_qty = fields.Float(string="Cantidad propuesta", readonly=True, digits="Product Unit of Measure")
    quantity = fields.Float(string="Confirmar cantidad", digits="Product Unit of Measure")

    @api.constrains("quantity", "proposed_qty")
    def _check_quantities(self):
        if any(line.quantity < 0 or line.quantity > line.proposed_qty for line in self):
            raise ValidationError(_("La cantidad a confirmar debe quedar dentro de la propuesta."))
