from collections import defaultdict

from odoo import _, api, Command, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.tools import SQL, float_is_zero, format_amount, formatLang


_FORECAST_UPDATE = object()


class NurseryForecast(models.Model):
    _name = "step.nursery.forecast"
    _description = "Forecast de vivero por nota de venta"
    _rec_name = "sale_id"
    _order = "id desc"
    _check_company_auto = True

    sale_id = fields.Many2one("sale.order", string="Nota de venta", required=True, ondelete="restrict",
                              check_company=True, index=True)
    company_id = fields.Many2one(related="sale_id.company_id", store=True, index=True)
    currency_id = fields.Many2one(related="sale_id.currency_id")
    partner_id = fields.Many2one(related="sale_id.partner_id", string="Cliente")
    order_date = fields.Datetime(related="sale_id.date_order", string="Fecha del pedido")
    delivery_date = fields.Datetime(related="sale_id.commitment_date", string="Fecha de entrega")
    state = fields.Selection([("draft", "Creado"), ("validated", "Validado"), ("valued", "Valorizado")],
                             default="draft", required=True, readonly=True, copy=False)
    production_ids = fields.Many2many("mrp.production", string="Órdenes de fabricación", readonly=True, copy=False)
    tray_count = fields.Float(string="Bandejas", readonly=True, copy=False)
    plant_count = fields.Float(string="Plantas", readonly=True, copy=False)
    validated_at = fields.Datetime(string="Resultados actualizados", readonly=True, copy=False)
    valued_at = fields.Datetime(string="Materiales calculados", readonly=True, copy=False)
    result_ids = fields.One2many("step.nursery.forecast.result", "forecast_id", string="Resultado", readonly=True)
    material_ids = fields.One2many("step.nursery.forecast.material", "forecast_id", string="Materiales", readonly=True)

    _sql_constraints = [
        ("one_forecast_per_sale", "UNIQUE(sale_id)", "Esta nota de venta ya tiene un Forecast."),
    ]

    @api.model_create_multi
    def create(self, vals_list):
        if any(set(vals) - {"sale_id"} for vals in vals_list):
            raise AccessError(_("Cree el Forecast seleccionando su nota de venta."))
        self._check_operator()
        return super().create(vals_list)

    def write(self, vals):
        if self.env.context.get("nursery_forecast_update") is _FORECAST_UPDATE:
            return super().write(vals)
        self._check_operator()
        if set(vals) - {"sale_id"} or self.filtered(lambda forecast: forecast.state != "draft"):
            raise AccessError(_("Los resultados y materiales cambian con las acciones del Forecast."))
        return super().write(vals)

    @api.constrains("sale_id")
    def _check_sale(self):
        for forecast in self:
            forecast.sale_id.check_access("read")
            if not forecast.company_id.step_nursery_company:
                raise UserError(_("Seleccione una nota de venta de una empresa de vivero."))

    def _check_operator(self):
        if not self.env.user.has_group("step_nursery_operations.group_nursery_operator"):
            raise AccessError(_("Se requiere acceso a Operación de vivero."))

    def _lock_forecast(self):
        self.ensure_one()
        self.check_access("write")
        self._check_operator()
        self.env.cr.execute(SQL("SELECT id FROM step_nursery_forecast WHERE id = %s FOR UPDATE", self.id))
        self.invalidate_recordset()

    def _save_calculation(self, values):
        return self.with_context(nursery_forecast_update=_FORECAST_UPDATE).write(values)

    def _orders(self):
        self.sale_id.check_access("read")
        sale = self.sale_id
        if sale.state != "sale":
            raise UserError(_("Confirme la nota de venta antes de validar el Forecast."))
        orders = self.env["mrp.production"].search([
            ("company_id", "=", self.company_id.id), ("state", "!=", "cancel"),
            "|", ("sale_line_id.order_id", "=", sale.id), ("step_nursery_plan_ids.sale_line_id.order_id", "=", sale.id),
        ]).filtered("step_is_nursery_manufacturing")
        if not orders:
            raise UserError(_("La nota de venta necesita al menos una orden de fabricación de vivero."))
        if any(
            ((order.sale_line_id | order.step_nursery_plan_ids.sale_line_id).order_id - sale)
            for order in orders
        ):
            raise UserError(_("Una orden de fabricación de esta selección pertenece a más de una nota de venta."))
        return orders

    def _company_amount(self, amount, date=None):
        company = self.company_id
        return company.currency_id._convert(amount, self.currency_id, company,
                                            date or fields.Date.to_date(self.order_date), round=False)

    def _posted_revenue(self):
        sale = self.sale_id
        invoice_lines = sale.order_line.invoice_lines.filtered(
            lambda line: line.move_id.state == "posted" and line.move_id.move_type in ("out_invoice", "out_refund")
        )
        if any(line.sale_line_ids.order_id - sale for line in invoice_lines):
            raise UserError(_("Hay una línea de factura compartida por varias notas. Separe su imputación para calcular el Forecast."))
        return sum(
            line.currency_id._convert(
                line.price_subtotal if line.move_id.move_type == "out_invoice" else -line.price_subtotal,
                self.currency_id, self.company_id, line.move_id.invoice_date or line.date, round=False,
            )
            for line in invoice_lines
        )

    def _result_rows(self, orders):
        revenue = self.sale_id.amount_untaxed
        actual_revenue = self._posted_revenue()
        moves = orders.move_raw_ids.filtered(lambda move: move.state != "cancel")
        material = self._company_amount(sum(moves.mapped("step_nursery_standard_component_total")))
        layers = moves.filtered(lambda move: move.state == "done").stock_valuation_layer_ids
        actual_material = -sum(self._company_amount(layer.value, fields.Date.to_date(
            layer.account_move_id.date or layer.stock_move_id.date
        )) for layer in layers)
        rows = [
            {"sequence": 10, "name": _("Venta neta"), "standard_amount": revenue, "actual_amount": actual_revenue},
            {"sequence": 20, "name": _("Materiales"), "standard_amount": material, "actual_amount": actual_material},
        ]
        standard_cost = material
        actual_cost = actual_material
        workorders = orders.workorder_ids.filtered(lambda workorder: workorder.state != "cancel")
        for work in workorders.grouped("operation_id").values():
            standard = self._company_amount(sum(work.mapped("step_nursery_standard_stage_total")))
            actual = sum(self._company_amount(item._cal_cost(), fields.Date.to_date(item.date_finished))
                         for item in work if item.state == "done")
            rows.append({"sequence": 30, "name": work.operation_id.name or _("Operaciones sin etapa de receta"),
                         "operation_id": work.operation_id.id, "standard_amount": standard, "actual_amount": actual})
            standard_cost += standard
            actual_cost += actual
        rows.extend([
            {"sequence": 40, "name": _("Total costos"), "standard_amount": standard_cost, "actual_amount": actual_cost},
            {"sequence": 50, "name": _("Margen"), "standard_amount": revenue - standard_cost,
             "actual_amount": actual_revenue - actual_cost},
            {"sequence": 60, "name": _("Margen (%)"), "value_kind": "percent",
             "standard_amount": (revenue - standard_cost) / revenue if revenue else 0.0,
             "actual_amount": (actual_revenue - actual_cost) / actual_revenue if actual_revenue else 0.0},
        ])
        return rows

    def action_validate(self):
        self._lock_forecast()
        orders = self._orders()
        plans = orders.step_nursery_plan_ids.filtered(lambda plan: plan.order_id == self.sale_id)
        trays = sum(orders.mapped("step_nursery_standard_trays"))
        unplanned = orders - plans.production_id
        plants = sum(plans.mapped("promised_units"))
        plants += sum(order._step_nursery_quality_totals()[1] for order in unplanned)
        vals = self._result_rows(orders)
        changes = {
            "production_ids": [Command.set(orders.ids)], "tray_count": trays, "plant_count": plants,
            "validated_at": fields.Datetime.now(), "state": "validated",
            "result_ids": [Command.clear(), *(Command.create(row) for row in vals)],
            "material_ids": [Command.clear()], "valued_at": False,
        }
        if self.state == "valued" and set(self.production_ids.ids) == set(orders.ids):
            changes.update(state="valued", valued_at=self.valued_at)
            del changes["material_ids"]
        self._save_calculation(changes)
        return True

    def _validated_orders(self):
        if self.state not in ("validated", "valued"):
            raise UserError(_("Valide el Forecast antes de calcular materiales."))
        orders = self._orders()
        if set(orders.ids) != set(self.production_ids.ids):
            raise UserError(_("Las órdenes cambiaron. Actualice los resultados antes de recalcular materiales."))
        return orders

    def _material_rows(self, orders):
        moves = orders.move_raw_ids.filtered(lambda move: move.state != "cancel")
        grouped = moves.grouped(lambda move: (move.product_id, move.location_id))
        locations_by_product = defaultdict(list)
        rows = []
        quants = self.env["stock.quant"].with_company(self.company_id)
        for (product, location), group in grouped.items():
            if any(location.parent_path.startswith(path) or path.startswith(location.parent_path)
                   for path in locations_by_product[product]):
                raise UserError(_("Las ubicaciones de origen de %s se superponen. Defina orígenes separados antes de valorizar.",
                                  product.display_name))
            locations_by_product[product].append(location.parent_path)
            uom = product.uom_id
            standard = sum(move.product_uom._compute_quantity(move.product_uom_qty, uom, round=False)
                           for move in group)
            consumed = sum(move.product_uom._compute_quantity(move.quantity, uom, round=False)
                           for move in group if move.state == "done")
            own_reserved = sum(line.product_uom_id._compute_quantity(line.quantity, uom, round=False)
                               for line in group.filtered(lambda move: move.state not in ("done", "cancel")).move_line_ids)
            stock, reserved = quants._read_group([
                ("product_id", "=", product.id), ("location_id", "child_of", location.id),
                ("location_id.usage", "=", "internal"), ("company_id", "in", [False, self.company_id.id]),
                ("owner_id", "=", False),
            ], aggregates=["quantity:sum", "reserved_quantity:sum"])[0]
            other_reserved = max(0.0, (reserved or 0.0) - own_reserved)
            available = (stock or 0.0) - other_reserved
            shortage = max(0.0, standard - consumed - max(0.0, available))
            unit_cost = self._company_amount(product.with_company(self.company_id).standard_price)
            rows.append({
                "product_id": product.id, "location_id": location.id, "uom_id": uom.id,
                "standard_qty": standard, "consumed_qty": consumed, "stock_qty": stock or 0.0,
                "reserved_qty": other_reserved, "available_qty": available, "shortage_qty": shortage,
                "unit_cost": unit_cost, "consumption_amount": standard * unit_cost,
            })
        return rows

    def _save_materials(self, orders):
        self._save_calculation({
            "state": "valued", "valued_at": fields.Datetime.now(),
            "material_ids": [Command.clear(), *(Command.create(row) for row in self._material_rows(orders))],
        })

    def action_value(self):
        self._lock_forecast()
        self._save_materials(self._validated_orders())
        return True

    def action_reserve(self):
        self._lock_forecast()
        orders = self._validated_orders()
        if self.state != "valued":
            raise UserError(_("Valorice el Forecast antes de reservar materiales."))
        reservable = orders.filtered(lambda order: order.state not in ("draft", "done", "cancel"))
        if not reservable:
            raise UserError(_("No hay órdenes de fabricación confirmadas con materiales por reservar."))
        reservable.check_access("write")
        reservable.action_assign()
        self._save_materials(orders)
        return True


class NurseryForecastLine(models.AbstractModel):
    _name = "step.nursery.forecast.line"
    _description = "Línea calculada del Forecast de vivero"
    _check_company_auto = True

    forecast_id = fields.Many2one("step.nursery.forecast", required=True, ondelete="cascade", index=True)
    company_id = fields.Many2one(related="forecast_id.company_id", store=True, index=True)
    currency_id = fields.Many2one(related="forecast_id.currency_id")

    def _check_calculation_update(self):
        if self.env.context.get("nursery_forecast_update") is not _FORECAST_UPDATE:
            raise AccessError(_("Calcule las líneas con las acciones del Forecast."))

    @api.model_create_multi
    def create(self, vals_list):
        self._check_calculation_update()
        return super().create(vals_list)

    def write(self, vals):
        self._check_calculation_update()
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_calculated_line(self):
        self._check_calculation_update()


class NurseryForecastResult(models.Model):
    _name = "step.nursery.forecast.result"
    _inherit = "step.nursery.forecast.line"
    _description = "Resultado consolidado del Forecast de vivero"
    _order = "sequence, id"
    _check_company_auto = True

    sequence = fields.Integer()
    name = fields.Char(string="Concepto o etapa", required=True)
    operation_id = fields.Many2one("mrp.routing.workcenter", string="Etapa", check_company=True, ondelete="set null")
    value_kind = fields.Selection([("amount", "Importe"), ("percent", "Porcentaje")], default="amount", required=True)
    standard_amount = fields.Float(string="Total estándar", digits="Product Price")
    actual_amount = fields.Float(string="Total real", digits="Product Price")
    standard_unit = fields.Float(string="Unitario estándar", digits="Product Price", compute="_compute_unit")
    actual_unit = fields.Float(string="Unitario real", digits="Product Price", compute="_compute_unit")

    @api.depends("forecast_id.tray_count", "standard_amount", "actual_amount", "value_kind")
    def _compute_unit(self):
        for line in self:
            trays = line.forecast_id.tray_count
            if line.value_kind == "percent":
                line.standard_unit = line.standard_amount
                line.actual_unit = line.actual_amount
            else:
                line.standard_unit = line.standard_amount / trays if trays else 0.0
                line.actual_unit = line.actual_amount / trays if trays else 0.0

    standard_unit_display = fields.Char(string="Unitario estándar", compute="_compute_display_values")
    standard_total_display = fields.Char(string="Total estándar", compute="_compute_display_values")
    actual_unit_display = fields.Char(string="Unitario real", compute="_compute_display_values")
    actual_total_display = fields.Char(string="Total real", compute="_compute_display_values")

    @api.depends("standard_unit", "standard_amount", "actual_unit", "actual_amount", "value_kind", "currency_id")
    def _compute_display_values(self):
        for line in self:
            if line.value_kind == "percent":
                standard = formatLang(self.env, line.standard_amount * 100, digits=2) + " %"
                actual = formatLang(self.env, line.actual_amount * 100, digits=2) + " %"
                line.standard_unit_display = line.standard_total_display = standard
                line.actual_unit_display = line.actual_total_display = actual
            else:
                trays = line.forecast_id.tray_count
                line.standard_unit_display = formatLang(self.env, line.standard_unit, digits=2) if trays else "—"
                line.actual_unit_display = formatLang(self.env, line.actual_unit, digits=2) if trays else "—"
                line.standard_total_display = format_amount(self.env, line.standard_amount, line.currency_id)
                line.actual_total_display = format_amount(self.env, line.actual_amount, line.currency_id)


class NurseryForecastMaterial(models.Model):
    _name = "step.nursery.forecast.material"
    _inherit = "step.nursery.forecast.line"
    _description = "Materiales consolidados del Forecast de vivero"
    _order = "product_id, location_id, id"
    _check_company_auto = True

    product_id = fields.Many2one("product.product", string="Producto", required=True, check_company=True, ondelete="restrict")
    location_id = fields.Many2one("stock.location", string="Origen", required=True, check_company=True, ondelete="restrict")
    uom_id = fields.Many2one("uom.uom", string="UdM", required=True, ondelete="restrict")
    unit_cost = fields.Float(string="Costo unitario", digits="Product Price")
    standard_qty = fields.Float(string="Consumo estándar", digits="Product Unit of Measure")
    consumed_qty = fields.Float(string="Consumo validado", digits="Product Unit of Measure")
    stock_qty = fields.Float(string="Stock total", digits="Product Unit of Measure")
    reserved_qty = fields.Float(string="Stock reservado por otras operaciones", digits="Product Unit of Measure")
    available_qty = fields.Float(string="Stock disponible", digits="Product Unit of Measure")
    shortage_qty = fields.Float(string="Escasez", digits="Product Unit of Measure")
    consumption_amount = fields.Monetary(string="Monto consumo")

    def action_open_purchase(self):
        self.ensure_one()
        self.check_access("read")
        self.env["purchase.order"].check_access("create")
        self.env["purchase.order.line"].check_access("create")
        forecast = self.forecast_id
        forecast._lock_forecast()
        material = next((row for row in forecast._material_rows(forecast._validated_orders())
                         if (row["product_id"], row["location_id"]) == (self.product_id.id, self.location_id.id)), None)
        if not material or float_is_zero(material["shortage_qty"], precision_rounding=self.uom_id.rounding):
            raise UserError(_("El componente ya no tiene escasez. Vuelva a valorizar el Forecast."))
        return {
            "type": "ir.actions.act_window", "res_model": "purchase.order", "view_mode": "form",
            "views": [(False, "form")], "target": "current", "name": _("Generar pedido"),
            "context": dict(self.env.context, default_company_id=self.company_id.id,
                            default_origin=forecast.sale_id.name, default_order_line=[Command.create({
                                "product_id": self.product_id.id, "product_qty": material["shortage_qty"],
                                "product_uom": self.uom_id.id,
                            })]),
        }
