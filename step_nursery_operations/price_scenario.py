from decimal import Decimal, ROUND_CEILING
from math import isfinite

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError


def _target_price(unit_cost, quantity, margin, currency_step, price_digits):
    """Round the required net sale up, then round the price up to a usable tick."""
    cost, quantity, margin, step = (Decimal(str(value)) for value in (unit_cost, quantity, margin, currency_step))
    required = (cost * quantity * 100 / ((100 - margin) * step)).to_integral_value(rounding=ROUND_CEILING) * step
    return float((required / quantity).quantize(Decimal(1).scaleb(-price_digits), rounding=ROUND_CEILING))


class NurseryProduction(models.Model):
    _inherit = "mrp.production"

    def _nursery_price_basis(self):
        self.ensure_one()
        self.check_access("read")
        if (self.company_id != self.env.company
                or not self.env.user.has_group("step_nursery_operations.group_nursery_operator")
                or not self.env.user.has_group("sales_team.group_sale_salesman")):
            raise AccessError(_("La simulación requiere permisos de Vivero y Ventas en la empresa activa."))
        if not self.step_is_nursery_manufacturing or self.state == "cancel":
            raise UserError(_("Seleccione una orden de fabricación de vivero vigente."))
        plans = self.step_nursery_plan_ids
        sales = (plans.sale_line_id | self.sale_line_id) or self.move_dest_ids.sale_line_id
        sales.check_access("read")
        sales.order_id.check_access("read")
        cycles = plans.cycle_id
        if not cycles and len(sales) == 1:
            program = sales.order_id.step_nursery_sales_program_id
            cycles = program.line_ids.filtered(lambda row: row.product_id == self.product_id).cycle_id
        bases = set(cycles.mapped("quantity_basis"))
        if len(bases) > 1:
            raise UserError(_("Revise la unidad comercial. Esta fabricación mezcla planes por planta y por bandeja."))
        basis = next(iter(bases), None)
        unit = self.env.ref("uom.product_uom_unit")
        quantity = self.product_qty
        if plans and basis == "trays":
            quantity = sum(plans.mapped("tray_count"))
        elif plans and basis == "plants":
            # Extras for germination and volume covered by other lots are not new sales.
            quantity = sum(plans.mapped("promised_units")) - sum(
                line.product_uom._compute_quantity(line.step_nursery_generic_allocated_qty, unit, round=False)
                for line in plans.sale_line_id
            )
        elif basis and self.product_uom_id.category_id == unit.category_id:
            quantity = self.product_uom_id._compute_quantity(quantity, unit, round=False)
        if quantity <= 0:
            raise UserError(_("La orden no tiene una cantidad comercial pendiente de fabricación."))
        label = {"plants": _("Planta"), "trays": _("Bandeja")}.get(basis, self.product_uom_id.display_name)
        price = 0
        if (len(sales) == 1 and sales.product_id == self.product_id and sales.order_id.state == "sale"
                and not sales.order_id.step_nursery_generic_order and sales.product_uom_qty > 0
                and sales.currency_id == self.company_id.currency_id):
            sale_unit = unit if basis else self.product_uom_id
            if sales.product_uom.category_id == sale_unit.category_id:
                sold = sales.product_uom._compute_quantity(sales.product_uom_qty, sale_unit, round=False)
                price = max(0, sales.price_subtotal / sold)
        return basis, label, quantity, price

    def _nursery_price_actual_cost(self, basis):
        self.ensure_one()
        if (self.state != "done" or not self.lot_producing_id or self.product_id.step_nursery_raw_output
                or self.product_id.step_nursery_wip_output or self.product_id.categ_id.step_nursery_consigned_seed):
            return 0
        if basis == "plants":
            return self.step_nursery_total_per_plant if self.step_nursery_useful_plants else 0
        # Tray-based orders use the same single-lot restrictions as the lot report.
        output = self.step_nursery_output_move_ids.move_line_ids.filtered(lambda line: line.quantity > 0)
        if (basis != "trays" or not self.step_nursery_plan_ids
                or not self.env.user.has_group("account.group_account_user")
                or self.product_uom_id.category_id != self.env.ref("uom.product_uom_unit").category_id
                or self.move_byproduct_ids.filtered(lambda move: move.state == "done" and move.quantity)
                or not output or any(line.lot_id != self.lot_producing_id for line in output)
                or self.search_count([("company_id", "=", self.company_id.id), ("id", "!=", self.id),
                                      ("state", "=", "done"), ("product_id", "=", self.product_id.id),
                                      ("lot_producing_id", "=", self.lot_producing_id.id)], limit=1)):
            return 0
        try:
            values = self._step_nursery_cost_values()
        except UserError:
            return 0
        total = values["material_cost"] + values["work_cost"] + values["overhead_cost"]
        return values["unit_cost"] if not self.company_id.currency_id.compare_amounts(total, self.step_nursery_actual_total) else 0

    def action_nursery_price_scenario(self):
        _basis, _label, quantity, price = self._nursery_price_basis()
        return {
            "type": "ir.actions.act_window", "name": _("Simular precio de venta"),
            "res_model": "step.nursery.price.scenario", "view_mode": "form", "target": "new",
            "context": {"default_production_id": self.id, "default_quantity": quantity, "default_net_price": price},
        }


class NurseryPriceScenario(models.TransientModel):
    _name = "step.nursery.price.scenario"
    _description = "Simulación de precio neto de vivero"

    production_id = fields.Many2one("mrp.production", string="Fabricación", required=True, readonly=True)
    currency_id = fields.Many2one(related="production_id.company_id.currency_id", compute_sudo=False, string="Moneda")
    unit_label = fields.Char(string="Unidad de venta", compute="_compute_basis")
    planned_qty = fields.Float(string="Unidades comerciales de la OF", compute="_compute_basis", digits="Product Unit of Measure")
    quantity = fields.Float(string="Cantidad a cotizar", required=True, digits="Product Unit of Measure")
    net_price = fields.Float(string="Precio neto por unidad", digits="Product Price")
    target_margin = fields.Float(string="Margen deseado sobre venta (%)", digits=(7, 2))
    revenue = fields.Monetary(string="Venta neta", compute="_compute_prices")
    standard_cost = fields.Float(string="Costo estándar unitario", compute="_compute_basis", digits=(16, 6))
    actual_cost = fields.Float(string="Costo real unitario", compute="_compute_basis", digits=(16, 6))
    material_ids = fields.Many2many("product.product", compute="_compute_basis")
    missing_prices = fields.Boolean(compute="_compute_basis")
    material_id = fields.Many2one("product.product", string="Insumo a probar")
    material_unit_id = fields.Many2one(related="material_id.uom_id", string="Unidad del insumo", compute_sudo=False)
    material_qty = fields.Float(string="Cantidad en la OF", compute="_compute_material", digits="Product Unit of Measure")
    material_price = fields.Float(string="Precio estándar del insumo", compute="_compute_material", digits=(16, 6))
    proposed_price = fields.Float(string="Nuevo precio del insumo", digits=(16, 6))
    scenario_cost = fields.Float(string="Costo unitario simulado", compute="_compute_prices", digits=(16, 6))
    scenario_profit = fields.Monetary(string="Margen simulado", compute="_compute_prices")
    scenario_margin = fields.Float(string="Margen simulado (%)", compute="_compute_prices", digits=(16, 2))
    scenario_target = fields.Float(string="Precio objetivo simulado", compute="_compute_prices", digits="Product Price")
    standard_profit = fields.Monetary(string="Margen estándar", compute="_compute_prices")
    actual_profit = fields.Monetary(string="Margen real", compute="_compute_prices")
    standard_margin = fields.Float(string="Margen estándar sobre venta (%)", compute="_compute_prices", digits=(16, 2))
    actual_margin = fields.Float(string="Margen real sobre venta (%)", compute="_compute_prices", digits=(16, 2))
    standard_target = fields.Float(string="Precio objetivo con costo estándar", compute="_compute_prices", digits="Product Price")
    actual_target = fields.Float(string="Precio objetivo con costo real", compute="_compute_prices", digits="Product Price")

    @api.depends("production_id")
    @api.depends_context("uid", "company")
    def _compute_basis(self):
        for trial in self:
            production = trial.production_id
            basis, label, qty, _price = production._nursery_price_basis() if production else (None, "", 0, 0)
            trial.unit_label, trial.planned_qty = label, qty
            trial.standard_cost = production.step_nursery_standard_total / qty if qty else 0
            trial.actual_cost = production._nursery_price_actual_cost(basis) if production else 0
            materials = production.move_raw_ids.filtered(
                lambda move: move.state != "cancel" and move.product_uom_qty > 0
            )
            trial.material_ids = materials.product_id
            trial.missing_prices = any(m.step_nursery_standard_unit_cost <= 0 for m in materials)

    @api.depends("production_id", "material_id", "material_ids")
    @api.depends_context("uid", "company")
    def _compute_material(self):
        for trial in self:
            # An onchange can wrap the selected product in a virtual record.
            product = trial.material_id._origin
            if product and product not in trial.material_ids._origin:
                raise ValidationError(_("Seleccione un insumo de la fabricación."))
            moves = trial.production_id._origin.move_raw_ids.filtered(
                lambda m: m.state != "cancel" and m.product_uom_qty > 0 and m.product_id._origin == product
            )
            qty = sum(m.product_uom._compute_quantity(m.product_uom_qty, product.uom_id, round=False) for m in moves)
            trial.material_qty = qty
            trial.material_price = sum(moves.mapped("step_nursery_standard_component_total")) / qty if qty else 0

    @api.onchange("material_id")
    def _onchange_material(self):
        self.proposed_price = self.material_price

    @api.depends("standard_cost", "actual_cost", "net_price", "target_margin", "quantity", "currency_id",
                 "material_id", "proposed_price", "material_price", "material_qty", "planned_qty")
    @api.depends_context("uid", "company")
    def _compute_prices(self):
        digits = self.env["decimal.precision"].precision_get("Product Price")
        for trial in self:
            if (not all(isfinite(v) for v in (trial.quantity, trial.net_price, trial.target_margin))
                    or trial.quantity < 0 or trial.net_price < 0 or not 0 <= trial.target_margin < 100):
                raise ValidationError(_("Use cantidades y precios no negativos y un margen desde 0 hasta menos de 100 %."))
            currency = trial.currency_id
            revenue = currency.round(trial.net_price * trial.quantity) if currency else 0
            trial.revenue = revenue
            if not isfinite(trial.proposed_price) or trial.proposed_price < 0:
                raise ValidationError(_("El precio simulado del insumo debe ser positivo o cero."))
            delta = 0
            if trial.material_id and trial.planned_qty:
                delta = (trial.proposed_price - trial.material_price) * trial.material_qty / trial.planned_qty
            trial.scenario_cost = trial.standard_cost + delta
            for key in ("standard", "actual", "scenario"):
                cost = trial[key + "_cost"]
                total = cost * trial.quantity if currency and cost > 0 else 0
                profit = revenue - total if revenue and total else 0
                trial[key + "_profit"] = currency.round(profit) if currency else 0
                trial[key + "_margin"] = 100 * profit / revenue if revenue else 0
                trial[key + "_target"] = _target_price(
                    cost, trial.quantity, trial.target_margin, currency.rounding, digits,
                ) if total else 0
