"""Stage billing uses native sales, manufacturing, ownership and valuation."""
from math import isfinite

from odoo import _, api, Command, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError

from .maquila import _RESERVATION_SCOPE


class MrpProduction(models.Model):
    _inherit = "mrp.production"

    step_nursery_maquila_sale_id = fields.Many2one(
        "sale.order", string="Nota de venta de maquila", check_company=True, ondelete="restrict",
    )

    @api.constrains("step_nursery_maquila_sale_id", "step_nursery_custody_id")
    def _check_maquila_sale(self):
        for mo in self.filtered("step_nursery_maquila_sale_id"):
            if (not mo.step_nursery_customer_id or mo.step_nursery_maquila_sale_id.partner_id.commercial_partner_id
                    != mo.step_nursery_customer_id.commercial_partner_id):
                raise ValidationError(_("La nota de venta debe corresponder al propietario de la maquila."))

    def write(self, vals):
        if "step_nursery_maquila_sale_id" in vals and self.env["step.nursery.service.bill"].search_count([
            ("production_id", "in", self.ids), ("invoice_id", "!=", False),
        ]):
            raise UserError(_("La nota de venta se conserva después de preparar un cobro de maquila."))
        return super().write(vals)

    def action_confirm(self):
        for mo in self.filtered(lambda row: row.step_nursery_custody_id and row.state == "draft"):
            for move in mo.move_raw_ids.filtered("step_nursery_component_custody_id"):
                move.location_id = move.step_nursery_component_custody_id.location_id
        return super().action_confirm()


class StockQuant(models.Model):
    _inherit = "stock.quant"

    def _get_gather_domain(self, product_id, location_id, lot_id=None, package_id=None, owner_id=None, strict=False):
        domain = super()._get_gather_domain(product_id, location_id, lot_id, package_id, owner_id, strict)
        if self.env.context.get("step_nursery_own_material") is _RESERVATION_SCOPE:
            domain += [("owner_id", "=", False)]
        return domain


class StockMove(models.Model):
    _inherit = "stock.move"

    step_nursery_component_custody_id = fields.Many2one(
        "step.nursery.custody", string="Custodia del componente", check_company=True, ondelete="restrict",
        help="Para un aporte adicional del cliente, seleccione su recepción. Vacío usa existencias propias, "
             "excepto la semilla principal de la orden, que conserva su custodia original.",
    )
    step_nursery_use_own_seed = fields.Boolean(
        string="Aporte propio", help="En una línea separada de la misma semilla permite consumir el aporte propio del vivero.",
    )

    @api.constrains("step_nursery_component_custody_id", "step_nursery_use_own_seed", "product_id",
                    "raw_material_production_id")
    def _check_component_custody(self):
        for move in self:
            custody = move.step_nursery_component_custody_id
            if custody and (move.step_nursery_use_own_seed or custody.product_id != move.product_id
                            or custody.owner_id != move.raw_material_production_id.step_nursery_customer_id):
                raise ValidationError(_("Seleccione una custodia del mismo producto y cliente de la maquila."))

    def write(self, vals):
        if {"step_nursery_component_custody_id", "step_nursery_use_own_seed"} & vals.keys():
            if self.filtered(lambda move: move.state not in ("draft", "cancel")):
                raise UserError(_("Defina el origen del componente antes de confirmar su movimiento."))
        return super().write(vals)

    def _step_seed_custody(self):
        self.ensure_one()
        if self.step_nursery_use_own_seed:
            return self.env["step.nursery.custody"]
        return self.step_nursery_component_custody_id or super()._step_seed_custody()

    def _update_reserved_quantity(self, need, location_id, lot_id=None, package_id=None, owner_id=None, strict=True):
        if self.raw_material_production_id.step_nursery_custody_id and not self._step_seed_custody():
            own = self.with_context(step_nursery_own_material=_RESERVATION_SCOPE)
            return super(StockMove, own)._update_reserved_quantity(
                need, location_id, lot_id, package_id, owner_id, strict)
        return super()._update_reserved_quantity(need, location_id, lot_id, package_id, owner_id, strict)


class NurseryServiceBill(models.Model):
    _inherit = "step.nursery.service.bill"

    basis = fields.Selection(selection_add=[("stage", "Etapa terminada")], ondelete={"stage": "cascade"})
    workorder_id = fields.Many2one("mrp.workorder", string="Etapa", check_company=True, ondelete="restrict")
    sale_line_id = fields.Many2one("sale.order.line", string="Servicio en nota de venta", check_company=True,
                                   ondelete="restrict")
    stage_quantity = fields.Float(string="Cantidad de cobro", digits="Product Unit of Measure")
    stage_uom_id = fields.Many2one(related="sale_line_id.product_uom", string="Unidad de cobro")
    material_ids = fields.Many2many("stock.move", string="Materiales propios a cobrar por separado",
                                   check_company=True, copy=False)

    @api.onchange("sale_line_id")
    def _onchange_stage_sale_line(self):
        if self.sale_line_id:
            self.service_id = self.sale_line_id.product_id
            self.price = self.sale_line_id.price_unit

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get("basis") == "stage" and vals.get("sale_line_id"):
                line = self.env["sale.order.line"].browse(vals["sale_line_id"])
                vals.update(service_id=line.product_id.id, price=line.price_unit)
        return super().create(vals_list)

    _sql_constraints = [
        ("stage_once", "UNIQUE(workorder_id)", "Esta etapa ya tiene una preparación de cobro."),
    ]

    @api.constrains("basis", "workorder_id", "sale_line_id", "stage_quantity", "material_ids", "production_id")
    def _check_stage_bill(self):
        for bill in self:
            if bill.basis != "stage":
                if bill.workorder_id or bill.sale_line_id or bill.material_ids:
                    raise ValidationError(_("Los cobros por etapa usan la modalidad Etapa terminada."))
                continue
            mo = bill.production_id
            line = bill.sale_line_id
            if (not bill.workorder_id or bill.workorder_id.production_id != mo or not line
                    or line.order_id != mo.step_nursery_maquila_sale_id or line.product_id != bill.service_id
                    or not isfinite(bill.stage_quantity) or bill.stage_quantity <= 0):
                raise ValidationError(_("Seleccione la OT, su servicio de la nota de venta y una cantidad positiva."))
            if any(move.raw_material_production_id != mo for move in bill.material_ids):
                raise ValidationError(_("Los materiales deben pertenecer a esta orden de fabricación."))

    def _get_service_qty(self):
        if self.basis == "stage":
            self._check_stage_bill()
            if self.workorder_id.state != "done" or self.sale_line_id.order_id.state != "sale":
                raise UserError(_("Termine la etapa y confirme su nota de venta antes de cobrar."))
            return self.stage_quantity
        return super()._get_service_qty()

    def action_create_invoice(self):
        self.ensure_one()
        if self.basis != "stage":
            return super().action_create_invoice()
        self.check_access("write")
        self.env.cr.execute("SELECT id FROM step_nursery_service_bill WHERE id=%s FOR UPDATE", (self.id,))
        self.invalidate_recordset()
        if self.invoice_id:
            self.invoice_id.check_access("read")
            return {"type": "ir.actions.act_window", "res_model": "account.move", "view_mode": "form",
                    "res_id": self.invoice_id.id}
        quantity = self._get_service_qty()
        if self.search_count([("production_id", "=", self.production_id.id),
                              ("invoice_id", "!=", False), ("basis", "!=", "stage")]):
            raise UserError(_("Esta orden ya tiene un cobro completo por bandejas o plantines."))
        line = self.sale_line_id
        line.check_access("write")
        self.env.cr.execute("SELECT id FROM sale_order_line WHERE id=%s FOR UPDATE", (line.id,))
        self.env.cr.execute("UPDATE sale_order_line SET write_date=write_date WHERE id=%s", (line.id,))
        line.invalidate_recordset()
        # Native qty_invoiced includes existing draft invoices and credits.
        if quantity > line.product_uom_qty - line.qty_invoiced:
            raise UserError(_("La cantidad supera el servicio pendiente de facturar en la nota de venta."))
        order = line.order_id
        invoice_lines = [Command.create(line._prepare_invoice_line(quantity=quantity))]
        if self.material_ids:
            self.env.cr.execute("SELECT id FROM stock_move WHERE id IN %s ORDER BY id FOR UPDATE",
                                (tuple(self.material_ids.ids),))
            self.env.cr.execute("UPDATE stock_move SET write_date=write_date WHERE id IN %s",
                                (tuple(self.material_ids.ids),))
        for move in self.material_ids:
            move.check_access("read")
            if (move.state != "done" or move.move_line_ids.filtered("owner_id") or move._step_seed_custody()
                    or self.search_count([("material_ids", "in", move.ids), ("invoice_id", "!=", False)])):
                raise UserError(_("Cobre solo materiales propios consumidos que no estén facturados."))
            qty = move.product_uom._compute_quantity(move.quantity, move.product_id.uom_id, round=False)
            price = order.pricelist_id._get_product_price(move.product_id, qty, uom=move.product_id.uom_id,
                                                         date=order.date_order)
            if qty <= 0 or price <= 0:
                raise UserError(_("Configure un precio de venta positivo para %s.", move.product_id.display_name))
            # The material already left stock through the MO. Its commercial
            # recovery must not procure a second physical delivery to the client.
            material_line = self.env["sale.order.line"].with_context(skip_procurement=True).create({
                "order_id": order.id, "product_id": move.product_id.id, "product_uom_qty": qty,
                "product_uom": move.product_id.uom_id.id, "price_unit": price,
            })
            invoice_lines.append(Command.create(material_line._prepare_invoice_line(quantity=qty)))
        values = order._prepare_invoice()
        values["invoice_line_ids"] = invoice_lines
        invoice = self.env["account.move"].with_company(self.company_id).create(values)
        # Use the guarded base implementation's parent, just as its own billing action does.
        from .maquila import NurseryServiceBill as BaseBill
        super(BaseBill, self).write({"invoice_id": invoice.id})
        return {"type": "ir.actions.act_window", "res_model": "account.move", "view_mode": "form",
                "res_id": invoice.id}


class SaleOrder(models.Model):
    _inherit = "sale.order"

    step_nursery_maquila_production_ids = fields.One2many("mrp.production", "step_nursery_maquila_sale_id")
    step_nursery_maquila_cost = fields.Monetary(string="Costo registrado de maquila", compute="_compute_maquila_cost",
                                               groups="account.group_account_user")
    step_nursery_maquila_margin = fields.Monetary(string="Margen de maquila", compute="_compute_maquila_cost",
                                                 groups="account.group_account_user")

    @api.depends("amount_untaxed", "currency_id", "date_order",
                 "step_nursery_maquila_production_ids.move_raw_ids.stock_valuation_layer_ids.value",
                 "step_nursery_maquila_production_ids.workorder_ids.time_ids.duration")
    def _compute_maquila_cost(self):
        for order in self:
            domain = [("step_nursery_maquila_sale_id", "=", order.id)]
            if self.env["mrp.production"].sudo().search_count(domain) != len(order.step_nursery_maquila_production_ids):
                raise AccessError(_("La rentabilidad requiere acceso a todas las fabricaciones de esta nota de venta."))
            cost = 0
            for mo in order.step_nursery_maquila_production_ids:
                material = -sum(mo.move_raw_ids.filtered(lambda move: move.state == "done").stock_valuation_layer_ids.mapped("value"))
                labor = sum(wo._cal_cost() for wo in mo.workorder_ids)
                allocations = self.env["step.nursery.batch.allocation.line"].search([
                    ("production_id", "=", mo.id), ("allocation_id.run_id.state", "=", "done"),
                ])
                cost += mo.company_id.currency_id._convert(material + labor + sum(allocations.mapped("amount")),
                    order.currency_id, order.company_id, order.date_order, round=False)
            order.step_nursery_maquila_cost = cost
            order.step_nursery_maquila_margin = order.amount_untaxed - cost if order.step_nursery_maquila_production_ids else 0
