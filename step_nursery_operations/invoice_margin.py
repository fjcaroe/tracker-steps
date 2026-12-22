from math import isclose, isfinite

from odoo import _, api, fields, models
from odoo.exceptions import AccessError
from odoo.tools import float_compare


_ACCOUNTING = "account.group_account_user"
_TYPES = ("out_invoice", "out_refund")
_SOURCES = [("posted", "Contabilizado"), ("valued", "Despacho valorizado"),
            ("allocated", "Prorrateado"), ("incomplete", "Por conciliar")]


def _split_cost(cost, quantity, quantities, currency_round, rounding):
    """One pool of valued stock per sale line and direction, including other invoices."""
    billed = sum(quantities)
    if (not quantities or not isfinite(cost) or not isfinite(quantity) or quantity <= 0
            or any(not isfinite(qty) or qty <= 0 for qty in quantities)
            or (billed > quantity and not isclose(billed, quantity, rel_tol=1e-12, abs_tol=rounding * 1e-8))):
        return []
    total = 0
    previous = 0
    result = []
    for qty in quantities:
        total += qty
        cumulative = currency_round(cost * min(total, quantity) / quantity)
        result.append(currency_round(cumulative - previous))
        previous = cumulative
    return result


class NurserySalesInvoice(models.Model):
    _inherit = "account.move"

    step_nursery_can_view_costs = fields.Boolean(compute="_compute_nursery_cost_access")
    step_nursery_invoice_items = fields.One2many(
        "account.move.line", "move_id", string="Costo por producto", readonly=True, copy=False,
        domain=[("display_type", "=", "product")], groups=_ACCOUNTING,
    )
    step_nursery_net_sales = fields.Monetary(string="Venta neta", compute="_compute_nursery_invoice_cost",
                                             currency_field="company_currency_id", groups=_ACCOUNTING)
    step_nursery_sales_cost = fields.Monetary(string="Costo de venta", compute="_compute_nursery_invoice_cost",
                                              currency_field="company_currency_id", groups=_ACCOUNTING)
    step_nursery_invoice_profit = fields.Monetary(string="Margen bruto", compute="_compute_nursery_invoice_cost",
                                                  currency_field="company_currency_id", groups=_ACCOUNTING)
    step_nursery_invoice_margin = fields.Float(string="Margen (%)", digits=(16, 2),
                                               compute="_compute_nursery_invoice_cost", groups=_ACCOUNTING)
    step_nursery_cost_status = fields.Selection(_SOURCES, string="Origen del costo",
                                               compute="_compute_nursery_invoice_cost", groups=_ACCOUNTING)
    step_nursery_cost_reason = fields.Char(string="Detalle del costo", compute="_compute_nursery_invoice_cost",
                                          groups=_ACCOUNTING)

    @api.depends_context("uid", "company")
    @api.depends("state", "move_type", "company_id.step_nursery_company")
    def _compute_nursery_cost_access(self):
        allowed = self.env.user.has_group(_ACCOUNTING) and self.env.company.step_nursery_company
        for doc in self:
            doc.step_nursery_can_view_costs = (
                allowed and doc.company_id == self.env.company and doc.state == "posted" and doc.move_type in _TYPES
            )

    @api.depends_context("company", "uid")
    @api.depends("step_nursery_can_view_costs", "step_nursery_invoice_items.step_nursery_net_sales",
                 "step_nursery_invoice_items.step_nursery_cost_status", "step_nursery_invoice_items.step_nursery_sales_cost")
    def _compute_nursery_invoice_cost(self):
        for doc in self:
            if not doc.step_nursery_can_view_costs:
                doc.step_nursery_net_sales = doc.step_nursery_sales_cost = 0
                doc.step_nursery_invoice_profit = doc.step_nursery_invoice_margin = 0
                doc.step_nursery_cost_status = "incomplete"
                doc.step_nursery_cost_reason = _("Solo ventas contabilizadas del vivero de la empresa activa.")
                continue
            lines, currency = doc.step_nursery_invoice_items, doc.company_currency_id
            net = currency.round(sum(lines.mapped("step_nursery_net_sales")))
            states = lines.mapped("step_nursery_cost_status")
            if not lines or "incomplete" in states:
                state = "incomplete"
                reason = _("Revise las líneas pendientes. No se calcula un margen parcial.")
            elif "allocated" in states:
                state = "allocated"
                reason = _("Incluye costos prorrateados por cantidad facturada sobre las entregas del pedido.")
            elif "valued" in states:
                state = "valued"
                reason = _("Incluye salidas o devoluciones valorizadas en Inventario.")
            else:
                state = "posted"
                reason = _("Costo reconocido en los apuntes del documento.")
            cost = currency.round(sum(lines.mapped("step_nursery_sales_cost"))) if state != "incomplete" else 0
            profit = currency.round(net - cost) if state != "incomplete" else 0
            doc.step_nursery_net_sales, doc.step_nursery_sales_cost = net, cost
            doc.step_nursery_invoice_profit = profit
            doc.step_nursery_invoice_margin = 100 * profit / net if not currency.is_zero(net) else 0
            doc.step_nursery_cost_status, doc.step_nursery_cost_reason = state, reason

    def _nursery_cost_form(self, view):
        self.ensure_one()
        self.check_access("read")
        if not self.step_nursery_can_view_costs:
            raise AccessError(_("Seleccione un documento de venta contabilizado del vivero con acceso a Contabilidad."))
        return {
            "type": "ir.actions.act_window", "res_model": "account.move", "res_id": self.id,
            "name": self.display_name, "views": [(self.env.ref(view).id, "form")], "target": "current",
        }

    def action_nursery_view_costs(self):
        return self._nursery_cost_form("step_nursery_operations.view_nursery_invoice_margin_form")

    def action_nursery_original_invoice(self):
        return self._nursery_cost_form("account.view_move_form")


class NurserySalesInvoiceItem(models.Model):
    _inherit = "account.move.line"

    step_nursery_net_sales = fields.Monetary(string="Neto", compute="_compute_nursery_item_cost",
                                             currency_field="company_currency_id", groups=_ACCOUNTING)
    step_nursery_sales_cost = fields.Monetary(string="Costo", compute="_compute_nursery_item_cost",
                                              currency_field="company_currency_id", groups=_ACCOUNTING)
    step_nursery_invoice_profit = fields.Monetary(string="Margen bruto", compute="_compute_nursery_item_cost",
                                                  currency_field="company_currency_id", groups=_ACCOUNTING)
    step_nursery_cost_status = fields.Selection(_SOURCES, string="Origen", compute="_compute_nursery_item_cost",
                                               groups=_ACCOUNTING)
    step_nursery_cost_reason = fields.Char(string="Detalle", compute="_compute_nursery_item_cost", groups=_ACCOUNTING)
    step_nursery_delivery_ids = fields.Many2many("stock.picking", string="Despachos y devoluciones",
                                                compute="_compute_nursery_item_cost", groups=_ACCOUNTING)

    def _nursery_posted_cost(self, cache):
        """Recognize only the expense side of a balanced invoice COGS pair."""
        doc = self.move_id
        key = ("cogs", doc.id)
        if key not in cache:
            cache[key] = doc.line_ids.filtered(lambda row: row.display_type == "cogs").grouped("product_id")
        rows = cache[key].get(self.product_id)
        if not rows:
            return None
        if "cogs_origin_id" in rows._fields and rows.cogs_origin_id:
            rows = rows.filtered(lambda row: row.cogs_origin_id == self)
        elif len(doc.step_nursery_invoice_items.filtered(lambda row: row.product_id == self.product_id)) != 1:
            return False
        expenses = rows.filtered(lambda row: row.account_id.account_type in ("expense", "expense_direct_cost"))
        cost = sum(expenses.mapped("balance"))
        if (not expenses or not self.company_currency_id.is_zero(sum(rows.mapped("balance")))
                or (cost >= 0 if doc.move_type == "out_refund" else cost <= 0)):
            return False
        return cost

    def _nursery_dispatches(self):
        doc = self.move_id
        if "dispatch_guide_ids" not in doc._fields:
            return self.env["stock.picking"]
        return doc.dispatch_guide_ids.filtered(
            lambda guide: guide.state == "confirmed" and guide.company_id == doc.company_id
        ).picking_id

    def _nursery_stock_cost(self, cache):
        doc, product, sale = self.move_id, self.product_id, self.sale_line_ids
        returning = doc.move_type == "out_refund"
        if self.quantity <= 0 or not product.is_storable or not self.product_uom_id:
            return {}, _("Revise la cantidad, el tipo de producto o el costo contabilizado.")
        if sale and (len(sale) != 1 or sale.product_id != product or sale.company_id != doc.company_id
                     or sale.order_id.state != "sale"
                     or sale.is_downpayment or sale.order_id.step_nursery_generic_order):
            return {}, _("El vínculo con el pedido es ambiguo o corresponde a un anticipo.")
        guides = self._nursery_dispatches()
        key = (doc.id if guides else False, sale.id, product.id, returning)
        if key in cache:
            return cache[key]
        if guides:
            moves = guides.move_ids
            peers = doc.step_nursery_invoice_items.filtered(lambda line: line.product_id == product)
            if any(row.sale_line_ids != sale for row in peers):
                return {}, _("Varias líneas de pedido comparten este producto en la guía.")
            if any(picking.company_id != doc.company_id or picking.state != "done"
                   or picking.dispatch_guide_ids.filtered(lambda g: g.state == "confirmed").invoice_id != doc
                   for picking in guides):
                return {}, _("Revise el estado de la guía y su factura vinculada.")
        elif sale:
            moves = sale.move_ids
            if returning:
                moves |= moves.returned_move_ids
            peers = sale.invoice_lines.filtered(lambda line: line.move_id.state == "posted"
                and line.move_id.move_type == doc.move_type and line.display_type == "product")
        else:
            return {}, _("Falta el vínculo con el pedido o con una guía de despacho confirmada.")
        if self not in peers or any(
                row.company_id != doc.company_id or row.product_id != product or row.sale_line_ids != sale
                or not row.product_uom_id or row.product_uom_id.category_id != product.uom_id.category_id
                or (row != self and (row._nursery_posted_cost(cache) is not None or row._nursery_dispatches() != guides))
                for row in peers):
            return {}, _("Hay documentos con vínculos o fuentes de costo distintos. Revise el pedido.")
        moves = moves.filtered(lambda m: m.company_id == doc.company_id and m.state == "done"
            and m.product_id == product and m.quantity > 0 and (
                (m.location_id.usage == "customer" and m.location_dest_id.usage == "internal") if returning else
                (m.location_id.usage == "internal" and m.location_dest_id.usage == "customer")))
        if not moves:
            return {}, (_("La nota de crédito no tiene una devolución física valorizada vinculada.")
                        if returning else _("No hay despachos completados de este producto."))
        if sale and any((m.sale_line_id or m.origin_returned_move_id.sale_line_id) != sale for m in moves):
            return {}, _("El despacho contiene otra línea de venta para el mismo producto.")
        if returning and any(not m.origin_returned_move_id for m in moves):
            return {}, _("La devolución no identifica el despacho original.")
        quantity, cost = 0, 0
        unit, currency = product.uom_id, doc.company_currency_id
        for move in moves:
            layers = move.stock_valuation_layer_ids
            qty = move.product_uom._compute_quantity(move.quantity, unit, round=False)
            valued = sum(layers.mapped("quantity"))
            value = sum(layers.mapped("value"))
            if (not layers or layers.company_id != doc.company_id or layers.product_id != product
                    or float_compare(valued, qty if returning else -qty, precision_rounding=unit.rounding)
                    or (value <= 0 if returning else value >= 0)):
                return {}, _("La cantidad entregada o devuelta no cuadra con la valoración de inventario.")
            quantity += qty
            cost -= value
        ordered = peers.sorted(lambda row: (row.move_id.date, row.move_id.id, row.id))
        portions = [row.product_uom_id._compute_quantity(row.quantity, unit, round=False) for row in ordered]
        amounts = _split_cost(cost, quantity, portions, currency.round, unit.rounding)
        complete = isclose(sum(portions), quantity, rel_tol=1e-12, abs_tol=unit.rounding * 1e-8)
        if not amounts or (returning and not complete):
            return {}, _("La cantidad facturada y los movimientos de inventario no se pueden conciliar.")
        allocated = len(ordered) > 1 or not complete
        status = "allocated" if allocated else "valued"
        reason = (_("Costo proporcional a la cantidad facturada sobre el volumen valorizado.") if allocated else
                  _("Costo de la devolución valorizada.") if returning else _("Costo del despacho valorizado."))
        cache[key] = ({row.id: (amount, status, moves.picking_id) for row, amount in zip(ordered, amounts)}, reason)
        return cache[key]

    @api.depends_context("uid", "company")
    @api.depends("move_id.step_nursery_can_view_costs", "display_type", "product_id", "quantity", "product_uom_id",
                 "balance", "move_id.line_ids.balance", "move_id.line_ids.account_id.account_type",
                 "sale_line_ids.invoice_lines.move_id.state", "sale_line_ids.invoice_lines.quantity",
                 "sale_line_ids.move_ids.state", "sale_line_ids.move_ids.quantity",
                 "sale_line_ids.move_ids.stock_valuation_layer_ids.value",
                 "sale_line_ids.move_ids.returned_move_ids.stock_valuation_layer_ids.value")
    def _compute_nursery_item_cost(self):
        cache = {}
        for line in self:
            allowed = line.display_type == "product" and line.move_id.step_nursery_can_view_costs
            net = -line.balance if allowed else 0
            cost, status = 0, "incomplete"
            deliveries = self.env["stock.picking"]
            reason = _("Falta un producto o el documento no está contabilizado en el vivero activo.")
            if allowed and line.product_id:
                try:
                    posted = line._nursery_posted_cost(cache)
                    if posted is False:
                        reason = _("Los apuntes de costo no se pueden conciliar con esta línea.")
                    elif posted is not None:
                        cost, status = posted, "posted"
                        reason = _("Apuntes de costo de venta de la factura.")
                    else:
                        costs, reason = line._nursery_stock_cost(cache)
                        if line.id in costs:
                            cost, status, deliveries = costs[line.id]
                except AccessError:
                    reason = _("Sin acceso al detalle del pedido, despacho o valoración.")
            line.step_nursery_net_sales = net
            line.step_nursery_sales_cost = cost
            line.step_nursery_invoice_profit = net - cost if status != "incomplete" else 0
            line.step_nursery_cost_status = status
            line.step_nursery_cost_reason = reason
            line.step_nursery_delivery_ids = deliveries
