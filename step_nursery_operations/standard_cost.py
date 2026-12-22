from math import isfinite

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError


class NurseryStandardComponent(models.Model):
    _inherit = "stock.move"

    step_nursery_catalog_cost = fields.Float(
        string="Costo", digits="Product Price", compute="_compute_step_nursery_catalog_cost",
        help="Costo del producto en la compañía de la orden, expresado en la unidad del componente.",
    )
    step_nursery_standard_unit_cost = fields.Float(
        string="Costo estándar", digits="Product Price", compute="_compute_step_nursery_standard_cost",
        inverse="_inverse_step_nursery_standard_cost",
    )
    step_nursery_cost_override = fields.Boolean(copy=True)
    step_nursery_manual_cost = fields.Float(digits="Product Price", copy=True)
    step_nursery_component_currency_id = fields.Many2one(related="company_id.currency_id")
    step_nursery_standard_component_total = fields.Monetary(
        string="Costo total estándar", currency_field="step_nursery_component_currency_id",
        compute="_compute_step_nursery_component_total",
    )

    @api.depends("company_id", "product_id", "product_id.standard_price", "product_id.uom_id", "product_uom")
    def _compute_step_nursery_catalog_cost(self):
        for move in self:
            product = move.product_id.with_company(move.company_id or self.env.company)
            move.step_nursery_catalog_cost = (
                product.uom_id._compute_price(product.standard_price, move.product_uom)
                if product and move.product_uom else 0
            )

    @api.depends("step_nursery_catalog_cost", "step_nursery_cost_override", "step_nursery_manual_cost")
    def _compute_step_nursery_standard_cost(self):
        for move in self:
            move.step_nursery_standard_unit_cost = (
                move.step_nursery_manual_cost if move.step_nursery_cost_override else move.step_nursery_catalog_cost
            )

    @api.depends("product_uom_qty", "step_nursery_standard_unit_cost")
    def _compute_step_nursery_component_total(self):
        for move in self:
            move.step_nursery_standard_component_total = move.product_uom_qty * move.step_nursery_standard_unit_cost

    def _inverse_step_nursery_standard_cost(self):
        for move in self:
            cost = move.step_nursery_standard_unit_cost
            if not isfinite(cost) or cost < 0:
                raise ValidationError(_("El costo estándar del componente debe ser mayor o igual a cero."))
            move.write({"step_nursery_cost_override": True, "step_nursery_manual_cost": cost})

    _sql_constraints = [
        ("nursery_manual_cost_nonnegative", "CHECK (step_nursery_manual_cost >= 0)",
         "El costo estándar del componente debe ser mayor o igual a cero."),
    ]


class NurseryRecipeStandardCost(models.Model):
    _inherit = "mrp.routing.workcenter"

    step_nursery_standard_tray_cost = fields.Float(string="Costo estándar por bandeja", digits="Product Price")

    @api.constrains("step_nursery_standard_tray_cost")
    def _check_step_nursery_standard_tray_cost(self):
        for operation in self:
            if not isfinite(operation.step_nursery_standard_tray_cost) or operation.step_nursery_standard_tray_cost < 0:
                raise ValidationError(_("El costo estándar por bandeja debe ser mayor o igual a cero."))


class NurseryStandardWorkorder(models.Model):
    _inherit = "mrp.workorder"

    step_nursery_standard_tray_cost = fields.Float(
        related="operation_id.step_nursery_standard_tray_cost", string="Costo estándar por bandeja",
    )
    step_nursery_standard_stage_total = fields.Monetary(
        string="Costo total estándar", currency_field="step_nursery_stage_currency_id",
        compute="_compute_step_nursery_standard_stage_total",
    )
    step_nursery_stage_currency_id = fields.Many2one(related="company_id.currency_id")

    @api.depends("production_id.step_nursery_standard_trays", "step_nursery_standard_tray_cost")
    def _compute_step_nursery_standard_stage_total(self):
        for workorder in self:
            workorder.step_nursery_standard_stage_total = (
                workorder.production_id.step_nursery_standard_trays * workorder.step_nursery_standard_tray_cost
            )


class NurseryManufacturingStandardCost(models.Model):
    _inherit = "mrp.production"

    step_nursery_standard_currency_id = fields.Many2one(related="company_id.currency_id")
    step_nursery_standard_trays = fields.Float(compute="_compute_step_nursery_standard_trays")
    step_nursery_standard_total = fields.Monetary(
        string="Costo total estándar", currency_field="step_nursery_standard_currency_id",
        compute="_compute_step_nursery_standard_total",
    )
    step_nursery_standard_tray_cost = fields.Float(
        string="Costo estándar por bandeja", digits="Product Price", compute="_compute_step_nursery_standard_total",
    )

    @api.depends("step_nursery_plan_ids.tray_count", "product_qty", "product_uom_id.step_quality_basis",
                 "company_id.step_nursery_company", "product_id", "sale_line_id.product_id",
                 "sale_line_id.order_id.step_nursery_sales_program_id.line_ids.product_id",
                 "sale_line_id.order_id.step_nursery_sales_program_id.line_ids.cycle_id.quantity_basis",
                 "move_raw_ids.state", "move_raw_ids.product_uom_qty", "move_raw_ids.product_uom",
                 "move_raw_ids.product_id.step_nursery_returnable_tray", "move_raw_ids.product_id.uom_id")
    def _compute_step_nursery_standard_trays(self):
        for production in self:
            trays = production._step_nursery_quality_totals()[0]
            # A native sales MO can precede the sowing plan. Unit-priced trays need
            # their operation costs even when the recipe contains no returnable tray.
            if (not trays and not production.step_nursery_plan_ids and production.company_id.step_nursery_company
                    and production.sale_line_id and production.product_uom_id == self.env.ref("uom.product_uom_unit")):
                # Manufacturing users need the unit basis only, never commercial amounts.
                sale = production.sale_line_id.sudo()
                program = sale.order_id.step_nursery_sales_program_id
                if program.company_id == production.company_id and sale.product_id == production.product_id:
                    cycles = program.line_ids.filtered(lambda row: row.product_id == production.product_id).cycle_id
                    if set(cycles.mapped("quantity_basis")) == {"trays"}:
                        trays = production.product_qty
            production.step_nursery_standard_trays = trays

    @api.depends("step_nursery_standard_trays", "move_raw_ids.state", "move_raw_ids.step_nursery_standard_component_total",
                 "workorder_ids.state", "workorder_ids.step_nursery_standard_stage_total")
    def _compute_step_nursery_standard_total(self):
        for production in self:
            moves = production.move_raw_ids.filtered(lambda move: move.state != "cancel")
            workorders = production.workorder_ids.filtered(lambda workorder: workorder.state != "cancel")
            total = sum(moves.mapped("step_nursery_standard_component_total")) + sum(
                workorders.mapped("step_nursery_standard_stage_total")
            )
            production.step_nursery_standard_total = total
            production.step_nursery_standard_tray_cost = (
                total / production.step_nursery_standard_trays if production.step_nursery_standard_trays else 0
            )
