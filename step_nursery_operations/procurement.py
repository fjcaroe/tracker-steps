from collections import defaultdict
from datetime import timedelta

from odoo import _, Command, api, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.tools import float_compare


_REQUIREMENTS_BUILD = object()


class NurseryPurchaseOrder(models.Model):
    _inherit = "purchase.order"

    step_nursery_company = fields.Boolean(related="company_id.step_nursery_company")
    step_nursery_can_create_bill = fields.Boolean(compute="_compute_nursery_bill_buttons")
    step_nursery_can_view_bill = fields.Boolean(compute="_compute_nursery_bill_buttons")

    def _nursery_visible_bills(self):
        """Only current, readable vendor bills. Keep the native history intact."""
        bills = self.env["account.move"]
        if not self or not bills.has_access("read"):
            return bills
        return bills.search([
            ("id", "in", self.invoice_ids.ids), ("company_id", "in", self.company_id.ids),
            ("move_type", "=", "in_invoice"), ("state", "!=", "cancel"),
        ])

    @api.depends_context("uid", "company")
    @api.depends("step_nursery_company", "state", "invoice_status", "invoice_ids.state", "invoice_ids.move_type")
    def _compute_nursery_bill_buttons(self):
        confirmed = self.filtered(lambda po: po.step_nursery_company and po.state in ("purchase", "done"))
        visible = confirmed._nursery_visible_bills()
        for order in self:
            # Native status accounts for the product policy, partial receipts,
            # draft bills and refunds, with Odoo's own quantity precision.
            order.step_nursery_can_create_bill = order in confirmed and order.invoice_status == "to invoice"
            order.step_nursery_can_view_bill = order in confirmed and bool(order.invoice_ids & visible)

    def action_view_nursery_bill(self):
        self.ensure_one()
        self.check_access("read")
        bills = self._nursery_visible_bills()
        if not bills or not self.step_nursery_company or self.state not in ("purchase", "done"):
            raise UserError(_("No hay una factura de proveedor disponible. Actualice el pedido de compra."))
        return self.action_view_invoice(invoices=bills)


class NurseryPurchaseRequirements(models.TransientModel):
    _name = "step.nursery.purchase.requirements"
    _description = "Necesidades de compra de vivero"

    company_id = fields.Many2one("res.company", default=lambda self: self.env.company, required=True, readonly=True)
    date_from = fields.Date(string="Desde")
    date_to = fields.Date(string="Hasta", default=lambda self: fields.Date.context_today(self) + timedelta(days=30), required=True)
    partner_id = fields.Many2one("res.partner", string="Cliente")
    line_ids = fields.One2many("step.nursery.purchase.requirement.line", "report_id")

    def _check_requirements_access(self):
        self.ensure_one()
        if (self.company_id != self.env.company or not self.company_id.step_nursery_company
                or not self.env.user.has_group("step_nursery_operations.group_nursery_operator")
                or not self.env.user.has_group("purchase.group_purchase_user")):
            raise AccessError(_("Se requiere acceso a Vivero y Compras para la empresa seleccionada."))
        if self.date_from and self.date_from > self.date_to:
            raise UserError(_("La fecha Desde debe ser anterior o igual a Hasta."))

    def _requirements(self):
        self._check_requirements_access()
        company = self.company_id
        orders = self.env["mrp.production"].search([
            ("company_id", "=", company.id), ("state", "not in", ["done", "cancel"]),
            ("step_is_nursery_manufacturing", "=", True), "|", "|",
            ("state", "!=", "draft"), ("sale_line_id.order_id.state", "=", "sale"),
            ("step_nursery_plan_ids.order_state", "=", "sale"),
        ])
        moves = orders.move_raw_ids.filtered(lambda move: move.state not in ("done", "cancel")
                                             and move.product_id.purchase_ok and move.location_id.usage == "internal")
        def promised(move):
            production = move.raw_material_production_id
            stages = production.step_nursery_plan_ids.stage_ids.filtered(lambda stage: stage.operation_id == move.operation_id)
            return min(stages.mapped("start_date"), default=False) or fields.Date.context_today(self, move.date)

        ordered = sorted(((promised(move), move) for move in moves), key=lambda item: (item[0], item[1].id))
        ordered = [(day, move) for day, move in ordered if day <= self.date_to]
        product_ids = moves.product_id.ids
        quants = self.env["stock.quant"]._read_group([
            ("company_id", "in", [False, company.id]), ("product_id", "in", product_ids),
            ("location_id.usage", "=", "internal"),
        ], ["product_id", "location_id", "owner_id", "lot_id"], ["quantity:sum", "reserved_quantity:sum"])
        stock = defaultdict(list)
        for product, location, owner, lot, total, reserved in quants:
            stock[product.id].append([location.parent_path, owner.id, lot.id, max(0, (total or 0) - (reserved or 0))])
        incoming = defaultdict(list)
        receipts = self.env["stock.move"].search([
            ("company_id", "=", company.id), ("product_id", "in", product_ids),
            ("purchase_line_id.order_id.state", "in", ["purchase", "done"]),
            ("state", "not in", ["draft", "done", "cancel"]),
            ("location_id.usage", "=", "supplier"), ("location_dest_id.usage", "=", "internal"),
        ], order="date, id")
        for receipt in receipts:
            incoming[receipt.product_id.id].append([
                fields.Date.context_today(self, receipt.date), receipt.location_dest_id.parent_path,
                set(receipt.move_dest_ids.ids), receipt.product_uom._compute_quantity(
                    receipt.product_uom_qty, receipt.product_id.uom_id, round=False),
            ])
        result = []
        for day, move in ordered:
            product = move.product_id
            uom = product.uom_id
            production = move.raw_material_production_id
            custody = move._step_seed_custody() if not move.step_nursery_use_own_seed else self.env["step.nursery.custody"]
            owner = custody.owner_id or move.restrict_partner_id
            lot = custody.lot_id
            path = (custody.location_id or move.location_id).parent_path
            demand = move.product_uom._compute_quantity(move.product_uom_qty, uom, round=False)
            reserved = sum(line.product_uom_id._compute_quantity(line.quantity, uom, round=False)
                           for line in move.move_line_ids if line.owner_id == owner and (not lot or line.lot_id == lot))
            reserved = min(demand, reserved)
            remaining = max(0.0, demand - reserved)
            free = 0.0
            for pool in stock[product.id]:
                location, owner_id, lot_id, quantity = pool
                if not location.startswith(path) or owner_id != owner.id or (lot and lot_id != lot.id):
                    continue
                allocated = min(remaining, quantity)
                pool[3] -= allocated
                remaining -= allocated
                free += allocated
            expected = 0.0
            if not owner:
                for pool in incoming[product.id]:
                    arrival, location, destinations, quantity = pool
                    if arrival > day or not location.startswith(path) or (destinations and move.id not in destinations):
                        continue
                    allocated = min(remaining, quantity)
                    pool[3] -= allocated
                    remaining -= allocated
                    expected += allocated
            partners = production.step_nursery_plan_ids.partner_id | production.sale_line_id.order_id.partner_id | production.move_dest_ids.sale_line_id.order_id.partner_id
            partner = partners if len(partners) == 1 else self.env["res.partner"]
            if (self.date_from and day < self.date_from) or (self.partner_id and partner != self.partner_id):
                continue
            result.append({
                "report_id": self.id, "move_id": move.id, "date": day, "partner_id": partner.id,
                "product_id": product.id, "uom_id": uom.id, "production_id": production.id,
                "required_qty": demand, "reserved_qty": reserved, "available_qty": free,
                "incoming_qty": expected, "purchase_qty": max(remaining, 0) if not owner else 0,
                "customer_qty": max(remaining, 0) if owner else 0,
            })
        return result

    def action_open(self):
        self.ensure_one()
        values = self._requirements()
        self.line_ids.unlink()
        self.env["step.nursery.purchase.requirement.line"].with_context(nursery_requirements_build=_REQUIREMENTS_BUILD).create(values)
        return {
            "type": "ir.actions.act_window", "name": _("Necesidades de compra"),
            "res_model": "step.nursery.purchase.requirement.line", "view_mode": "list,pivot",
            "views": [(self.env.ref("step_nursery_operations.view_nursery_purchase_requirement_list").id, "list"),
                      (self.env.ref("step_nursery_operations.view_nursery_purchase_requirement_pivot").id, "pivot")],
            "domain": [("report_id", "=", self.id)], "context": {"create": False, "edit": False},
        }


class NurseryPurchaseRequirementLine(models.TransientModel):
    _name = "step.nursery.purchase.requirement.line"
    _description = "Necesidad de material por orden y cliente"
    _order = "date, id"

    report_id = fields.Many2one("step.nursery.purchase.requirements", required=True, ondelete="cascade")
    company_id = fields.Many2one(related="report_id.company_id")
    move_id = fields.Many2one("stock.move", required=True, ondelete="cascade")
    production_id = fields.Many2one("mrp.production", string="Orden de fabricación")
    partner_id = fields.Many2one("res.partner", string="Cliente")
    date = fields.Date(string="Fecha de necesidad")
    product_id = fields.Many2one("product.product", string="Material")
    uom_id = fields.Many2one("uom.uom", string="UdM")
    required_qty = fields.Float(string="Necesidad", digits="Product Unit of Measure")
    reserved_qty = fields.Float(string="Reservado", digits="Product Unit of Measure")
    available_qty = fields.Float(string="Existencias disponibles", digits="Product Unit of Measure")
    incoming_qty = fields.Float(string="Recepciones confirmadas a tiempo", digits="Product Unit of Measure")
    purchase_qty = fields.Float(string="Comprar", digits="Product Unit of Measure")
    customer_qty = fields.Float(string="Aportar por cliente", digits="Product Unit of Measure")

    @api.model_create_multi
    def create(self, vals_list):
        if self.env.context.get("nursery_requirements_build") is not _REQUIREMENTS_BUILD:
            raise AccessError(_("Genere las necesidades desde el informe de compras."))
        return super().create(vals_list)

    def action_open_purchase(self):
        self.ensure_one()
        self.check_access("read")
        self.env["purchase.order"].check_access("create")
        self.env["purchase.order.line"].check_access("create")
        row = next((value for value in self.report_id._requirements() if value["move_id"] == self.move_id.id), None)
        if not row or float_compare(row["purchase_qty"], 0, precision_rounding=self.uom_id.rounding) <= 0:
            raise UserError(_("La necesidad de compra ya no está pendiente. Actualice el informe."))
        return {
            "type": "ir.actions.act_window", "name": _("Propuesta de compra"),
            "res_model": "purchase.order", "views": [(False, "form")], "target": "current",
            "context": dict(self.env.context, default_company_id=self.company_id.id,
                            default_origin=self.production_id.name, default_order_line=[Command.create({
                                "product_id": self.product_id.id, "product_uom": self.uom_id.id,
                                "product_qty": row["purchase_qty"], "date_planned": self.date,
                            })]),
        }
