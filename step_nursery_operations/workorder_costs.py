from datetime import timedelta
from math import isfinite

from odoo import _, api, Command, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError


_VALUATION = object()


class NurseryTimeCost(models.Model):
    _inherit = "mrp.workcenter.productivity"

    step_nursery_currency_id = fields.Many2one(related="company_id.currency_id")
    step_nursery_contract_rate = fields.Float(
        string="Costo hora", digits=(16, 6), compute="_compute_nursery_contract_rate", store=True,
        groups="step_nursery_operations.group_nursery_operator",
    )
    step_nursery_contract_found = fields.Boolean(
        string="Contrato vigente", compute="_compute_nursery_contract_rate", store=True,
        groups="step_nursery_operations.group_nursery_operator",
    )
    step_nursery_employee_cost = fields.Monetary(
        string="Costo empleado", currency_field="step_nursery_currency_id",
        compute="_compute_nursery_employee_cost", groups="step_nursery_operations.group_nursery_operator",
    )

    @api.depends("workorder_id", "employee_id", "date_start", "company_id")
    def _compute_nursery_contract_rate(self):
        contracts = self.env["hr.contract"].sudo()
        for line in self:
            matches = contracts.browse()
            if ("cost_hora" in contracts._fields and line.workorder_id.step_is_nursery_manufacturing
                    and line.employee_id and line.date_start and line.company_id):
                day = fields.Date.context_today(line.with_context(tz="America/Santiago"), line.date_start)
                matches = contracts.search([
                    ("employee_id", "=", line.employee_id.id), ("company_id", "=", line.company_id.id),
                    ("date_start", "<=", day),
                    "|", "&", ("state", "=", "open"), ("date_end", "=", False),
                    "&", ("state", "in", ("open", "close")), ("date_end", ">=", day),
                ], limit=2)
            line.step_nursery_contract_found = len(matches) == 1
            line.step_nursery_contract_rate = matches.cost_hora if len(matches) == 1 else 0

    @api.depends("step_nursery_contract_rate", "step_nursery_hours_worked", "date_end")
    def _compute_nursery_employee_cost(self):
        for line in self:
            line.step_nursery_employee_cost = (
                line.step_nursery_contract_rate * line.step_nursery_hours_worked if line.date_end else 0
            )


class NurseryEquipmentCost(models.Model):
    _inherit = "maintenance.equipment"

    step_nursery_hourly_cost = fields.Float(string="Costo hora máquina", digits="Product Price")

    @api.constrains("step_nursery_hourly_cost")
    def _check_nursery_hourly_cost(self):
        if any(not isfinite(equipment.step_nursery_hourly_cost) or equipment.step_nursery_hourly_cost < 0 for equipment in self):
            raise ValidationError(_("El costo hora máquina debe ser finito y no negativo."))


class NurseryStageEquipment(models.Model):
    _inherit = "step.nursery.event"

    step_nursery_equipment_id = fields.Many2one(
        "maintenance.equipment", string="Equipo de producción", check_company=True, ondelete="restrict",
    )
    step_nursery_equipment_rate = fields.Float(
        string="Costo hora máquina", digits="Product Price", compute="_compute_equipment_standard", store=True,
    )
    step_nursery_equipment_capacity = fields.Float(
        string="Rendimiento hr", digits="Product Unit of Measure", compute="_compute_equipment_standard", store=True,
    )
    step_nursery_equipment_capacity_uom_id = fields.Many2one(
        "uom.uom", string="UdM rendimiento", compute="_compute_equipment_standard", store=True,
    )
    step_nursery_actual_rate = fields.Float(
        string="Rendimiento real", digits="Product Unit of Measure", compute="_compute_nursery_equipment_amounts",
    )
    step_nursery_equipment_total = fields.Monetary(
        string="Costo total máquina", currency_field="step_nursery_event_currency_id",
        compute="_compute_nursery_equipment_amounts",
    )
    step_nursery_event_currency_id = fields.Many2one(related="company_id.currency_id")

    @api.depends("step_nursery_equipment_id", "uom_id")
    def _compute_equipment_standard(self):
        for event in self:
            equipment = event.step_nursery_equipment_id
            unit = equipment.step_nursery_capacity_uom_id
            capacity = equipment.step_nursery_capacity_per_hour
            if unit and event.uom_id and unit.category_id == event.uom_id.category_id:
                capacity = unit._compute_quantity(capacity, event.uom_id, round=False)
                unit = event.uom_id
            event.step_nursery_equipment_rate = equipment.step_nursery_hourly_cost
            event.step_nursery_equipment_capacity = capacity
            event.step_nursery_equipment_capacity_uom_id = unit

    @api.depends("quantity", "step_nursery_output_hours", "step_nursery_equipment_rate")
    def _compute_nursery_equipment_amounts(self):
        for event in self:
            hours = event.step_nursery_output_hours
            event.step_nursery_actual_rate = event.quantity / hours if hours else 0
            event.step_nursery_equipment_total = hours * event.step_nursery_equipment_rate

    @api.constrains("step_nursery_equipment_id", "company_id")
    def _check_nursery_equipment_company(self):
        if any(event.step_nursery_equipment_id.company_id and event.step_nursery_equipment_id.company_id != event.company_id
               for event in self.filtered("step_nursery_equipment_id")):
            raise ValidationError(_("Seleccione un equipo de la compañía de la OT."))


class NurseryComponentCost(models.Model):
    _inherit = "stock.move"

    step_nursery_material_unit_cost = fields.Float(
        string="Costo unitario", digits="Product Price", compute="_compute_nursery_actual_material_cost",
    )
    step_nursery_actual_material_cost = fields.Monetary(
        string="Costo materiales", currency_field="step_nursery_component_currency_id",
        compute="_compute_nursery_actual_material_cost",
    )
    step_nursery_material_cost_source = fields.Selection([
        ("unused", "Sin consumo"), ("catalog", "Catálogo"), ("valued", "Inventario valorizado"),
        ("cancel", "Cancelado"),
    ], string="Origen del costo", compute="_compute_nursery_actual_material_cost")

    @api.depends("quantity", "picked", "state", "step_nursery_catalog_cost", "stock_valuation_layer_ids.value")
    def _compute_nursery_actual_material_cost(self):
        for move in self:
            consumed = move.quantity if move.picked or move.state == "done" else 0
            valuation = move.sudo().stock_valuation_layer_ids
            total = consumed * move.step_nursery_catalog_cost if move.state != "cancel" else 0
            source = "catalog" if consumed else "unused"
            if move.state == "done" and valuation:
                total = -sum(valuation.mapped("value"))
                source = "valued"
            move.step_nursery_material_cost_source = "cancel" if move.state == "cancel" else source
            move.step_nursery_actual_material_cost = total
            move.step_nursery_material_unit_cost = total / consumed if consumed else move.step_nursery_catalog_cost


class NurseryWorkcenterCost(models.Model):
    _inherit = "mrp.workcenter"

    step_nursery_cost_center_id = fields.Many2one(
        "account.analytic.account", string="Centro de costo de vivero", check_company=True, ondelete="restrict",
    )


class NurseryWorkorderCosts(models.Model):
    _inherit = "mrp.workorder"

    step_nursery_planned_start = fields.Date(string="Inicio planificado", compute="_compute_nursery_stage_schedule")
    step_nursery_planned_end = fields.Date(string="Término planificado", compute="_compute_nursery_stage_schedule")
    step_nursery_planned_days = fields.Integer(string="Días planificados", compute="_compute_nursery_stage_schedule")
    step_nursery_valuation_conversion_cost = fields.Monetary(
        string="Costo de conversión valorizado", currency_field="step_nursery_stage_currency_id", readonly=True, copy=False,
    )
    step_nursery_valuation_ready = fields.Boolean(readonly=True, copy=False)
    step_nursery_other_cost_ids = fields.One2many("step.nursery.workorder.expense", "workorder_id", string="Otros costos")
    step_nursery_allocated_cost_ids = fields.Many2many(
        "step.nursery.batch.allocation.line", compute="_compute_nursery_stage_costs", compute_sudo=True, string="Repartos semanales",
    )
    step_nursery_component_cost = fields.Monetary(string="Componentes", currency_field="step_nursery_stage_currency_id", compute="_compute_nursery_stage_costs", compute_sudo=True)
    step_nursery_raw_cost = fields.Monetary(string="Materia prima", currency_field="step_nursery_stage_currency_id", compute="_compute_nursery_stage_costs", compute_sudo=True)
    step_nursery_personnel_cost = fields.Monetary(string="Personal", currency_field="step_nursery_stage_currency_id", compute="_compute_nursery_stage_costs", compute_sudo=True)
    step_nursery_machine_cost = fields.Monetary(string="Maquinaria", currency_field="step_nursery_stage_currency_id", compute="_compute_nursery_stage_costs", compute_sudo=True)
    step_nursery_other_cost = fields.Monetary(string="Otros gastos", currency_field="step_nursery_stage_currency_id", compute="_compute_nursery_stage_costs", compute_sudo=True)
    step_nursery_allocated_cost = fields.Monetary(string="Costos asignados", currency_field="step_nursery_stage_currency_id", compute="_compute_nursery_stage_costs", compute_sudo=True)
    step_nursery_total_cost = fields.Monetary(string="Costo total", currency_field="step_nursery_stage_currency_id", compute="_compute_nursery_stage_costs", compute_sudo=True)

    @api.depends("production_id.step_nursery_plan_ids.stage_ids.start_date",
                 "production_id.step_nursery_plan_ids.stage_ids.end_date",
                 "production_id.step_nursery_plan_ids.stage_ids.operation_id", "operation_id")
    def _compute_nursery_stage_schedule(self):
        for order in self:
            stages = order.production_id.step_nursery_plan_ids.stage_ids.filtered(
                lambda stage: stage.operation_id == order.operation_id)
            start = min(stages.mapped("start_date"), default=False)
            end = max(stages.mapped("end_date"), default=False)
            order.step_nursery_planned_start = start
            order.step_nursery_planned_end = end
            order.step_nursery_planned_days = (end - start).days + 1 if start and end else 0

    def write(self, vals):
        if {"step_nursery_valuation_ready", "step_nursery_valuation_conversion_cost"} & vals.keys() and self.env.context.get("nursery_valuation_write") is not _VALUATION:
            raise AccessError(_("El costo de conversión valorizado se fija al cerrar la fabricación."))
        return super().write(vals)

    @api.model_create_multi
    def create(self, vals_list):
        if any({"step_nursery_valuation_ready", "step_nursery_valuation_conversion_cost"} & vals.keys() for vals in vals_list):
            raise AccessError(_("El costo de conversión valorizado se fija al cerrar la fabricación."))
        return super().create(vals_list)

    def _cal_cost(self, date=False):
        if not self.env.context.get("nursery_registered_valuation"):
            return super()._cal_cost(date)
        prepared = self.filtered("step_nursery_valuation_ready")
        untouched = self - prepared
        total = sum(prepared.mapped("step_nursery_valuation_conversion_cost"))
        if untouched:
            total += super(NurseryWorkorderCosts, untouched)._cal_cost(date)
        return total

    def _nursery_allocation_share(self, line):
        self.ensure_one()
        week = line.allocation_id.run_id.week_start
        def overlap(order):
            stages = order.production_id.step_nursery_plan_ids.stage_ids.filtered(
                lambda stage: stage.operation_id == order.operation_id)
            return sum(any(stage.start_date <= week + timedelta(days=day) <= stage.end_date for stage in stages)
                       for day in range(7))
        all_orders = self.production_id.workorder_ids.filtered(lambda order: order.state != "cancel")
        specific = all_orders.filtered(lambda order: order.workcenter_id.step_nursery_cost_center_id == line.allocation_id.center_id)
        peers = (specific or all_orders.filtered(lambda order: not order.workcenter_id.step_nursery_cost_center_id)).sorted("id")
        if self not in peers:
            return 0
        weights = [overlap(order) for order in peers]
        total = sum(weights)
        if not total:
            return 0
        pos = peers.ids.index(self.id)
        currency = self.company_id.currency_id
        before = sum(weights[:pos])
        return currency.round(line.amount * (before + weights[pos]) / total) - currency.round(line.amount * before / total)

    def action_nursery_refresh_pending_rates(self):
        self.check_access("write")
        if not self.env.user.has_group("step_nursery_operations.group_nursery_manager"):
            raise AccessError(_("La revisión del costo horario requiere un administrador de vivero."))
        pending = self.filtered(lambda order: order.state not in ("done", "cancel")).time_ids.filtered(
            lambda line: line.employee_id and not line.step_nursery_contract_found
        )
        pending._compute_nursery_contract_rate()
        return True

    @api.depends("move_raw_ids.step_nursery_actual_material_cost", "move_raw_ids.product_id.step_nursery_raw_output",
                 "time_ids.step_nursery_employee_cost", "step_nursery_stage_output_ids.step_nursery_equipment_total",
                 "step_nursery_finished_output_ids.step_nursery_equipment_total", "step_nursery_irrigation_event_ids.step_nursery_equipment_total", "step_nursery_other_cost_ids.amount", "step_nursery_planned_start", "step_nursery_planned_end",
                 "workcenter_id.step_nursery_cost_center_id", "production_id.step_nursery_batch_allocation_ids.amount",
                 "production_id.step_nursery_batch_allocation_ids.allocation_id.run_state")
    def _compute_nursery_stage_costs(self):
        for order in self:
            moves = order.move_raw_ids.filtered(lambda move: move.state != "cancel")
            raw = moves.filtered(lambda move: move.product_id.step_nursery_raw_output)
            order.step_nursery_component_cost = sum((moves - raw).mapped("step_nursery_actual_material_cost"))
            order.step_nursery_raw_cost = sum(raw.mapped("step_nursery_actual_material_cost"))
            order.step_nursery_personnel_cost = sum(order.time_ids.mapped("step_nursery_employee_cost"))
            outputs = order.step_nursery_stage_output_ids | order.step_nursery_finished_output_ids | order.step_nursery_irrigation_event_ids
            order.step_nursery_machine_cost = sum(outputs.mapped("step_nursery_equipment_total"))
            if not outputs.filtered("step_nursery_equipment_id") and not order.time_ids.filtered("step_nursery_contract_found"):
                order.step_nursery_machine_cost = super(NurseryWorkorderCosts, order)._cal_cost()
            order.step_nursery_other_cost = sum(order.step_nursery_other_cost_ids.mapped("amount"))
            allocations = order.production_id.step_nursery_batch_allocation_ids.filtered(
                lambda line: line.allocation_id.run_state == "done" and order._nursery_allocation_share(line))
            order.step_nursery_allocated_cost_ids = allocations
            order.step_nursery_allocated_cost = sum(order._nursery_allocation_share(line) for line in allocations)
            order.step_nursery_total_cost = sum((
                order.step_nursery_component_cost, order.step_nursery_raw_cost, order.step_nursery_personnel_cost,
                order.step_nursery_machine_cost, order.step_nursery_other_cost, order.step_nursery_allocated_cost,
            ))


class NurseryLotCost(models.Model):
    _inherit = "stock.lot"

    # Scrap can be recorded against the lot after the manufacturing order closes.
    step_nursery_cost_scrap_ids = fields.One2many("stock.scrap", "lot_id", string="Mermas del lote", readonly=True)


def _plant_cost_field(label):
    return fields.Float(
        string=label, digits=(16, 6), compute="_compute_nursery_plant_costs", compute_sudo=True,
        groups="step_nursery_operations.group_nursery_operator",
    )


class NurseryMOActualCost(models.Model):
    _inherit = "mrp.production"

    step_nursery_batch_allocation_ids = fields.One2many(
        "step.nursery.batch.allocation.line", "production_id", string="Repartos por lote",
    )
    step_nursery_unassigned_material_cost = fields.Monetary(
        string="Materiales sin etapa", currency_field="step_nursery_standard_currency_id", compute="_compute_nursery_actual_total", compute_sudo=True,
    )
    step_nursery_unassigned_overhead = fields.Monetary(
        string="Reparto sin etapa", currency_field="step_nursery_standard_currency_id", compute="_compute_nursery_actual_total", compute_sudo=True,
    )
    step_nursery_actual_total = fields.Monetary(
        string="Costo real total", currency_field="step_nursery_standard_currency_id", compute="_compute_nursery_actual_total", compute_sudo=True,
    )
    step_nursery_useful_plants = fields.Float(
        string="Plantas buenas", digits="Product Unit of Measure", compute="_compute_nursery_plant_costs",
        compute_sudo=True, groups="step_nursery_operations.group_nursery_operator",
    )
    step_nursery_material_per_plant = _plant_cost_field("Materiales por planta")
    step_nursery_personnel_per_plant = _plant_cost_field("Mano de obra por planta")
    step_nursery_overhead_per_plant = _plant_cost_field("Costos asignados por planta")
    step_nursery_machine_per_plant = _plant_cost_field("Maquinaria por planta")
    step_nursery_other_per_plant = _plant_cost_field("Otros gastos por planta")
    step_nursery_abnormal_per_plant = _plant_cost_field("Descuento por merma anormal por planta")
    step_nursery_total_per_plant = _plant_cost_field("Costo por planta buena")

    def _nursery_plant_cost_basis(self):
        self.ensure_one()
        product = self.product_id
        if (self.state != "done" or not self.lot_producing_id
                or product.step_nursery_raw_output or product.step_nursery_wip_output
                or product.categ_id.step_nursery_consigned_seed
                or set(self.step_nursery_plan_ids.cycle_id.mapped("quantity_basis")) != {"plants"}
                or self.product_uom_id.category_id != self.env.ref("uom.product_uom_unit").category_id
                or self.product_uom_id.step_quality_basis in ("tray", "weight")
                or self.move_byproduct_ids.filtered(lambda m: m.state == "done" and m.quantity)):
            return {}
        output = self.step_nursery_output_move_ids.move_line_ids.filtered(lambda line: line.quantity > 0)
        if not output or any(line.lot_id != self.lot_producing_id for line in output):
            return {}
        if self.search_count([
            ("company_id", "=", self.company_id.id), ("id", "!=", self.id), ("state", "=", "done"),
            ("product_id", "=", product.id), ("lot_producing_id", "=", self.lot_producing_id.id),
        ], limit=1):
            return {}
        try:
            values = self._step_nursery_cost_values()
        except UserError:
            # Unclassified scrap or non-positive output must not prevent opening the order.
            return {}
        # The order can still include estimated catalog prices. Don't mix them with inventory values.
        total = values["material_cost"] + values["work_cost"] + values["overhead_cost"]
        if self.company_id.currency_id.compare_amounts(total, self.step_nursery_actual_total):
            return {}
        return values

    @api.depends(
        "state", "product_id.step_nursery_raw_output", "product_id.step_nursery_wip_output",
        "product_id.categ_id.step_nursery_consigned_seed", "product_uom_id.category_id",
        "product_uom_id.step_quality_basis", "step_nursery_plan_ids.cycle_id.quantity_basis", "step_nursery_actual_total",
        "move_finished_ids.quantity", "move_finished_ids.state", "move_finished_ids.move_line_ids.lot_id",
        "lot_producing_id.step_nursery_cost_scrap_ids.state", "lot_producing_id.step_nursery_cost_scrap_ids.scrap_qty",
        "lot_producing_id.step_nursery_cost_scrap_ids.step_nursery_waste_kind",
        "lot_producing_id.step_nursery_cost_scrap_ids.product_uom_id",
    )
    def _compute_nursery_plant_costs(self):
        for production in self:
            values = production._nursery_plant_cost_basis()
            useful = values.get("useful", 0)
            orders = production.workorder_ids.filtered(lambda order: order.state != "cancel") if useful else None
            production.step_nursery_useful_plants = useful
            production.step_nursery_material_per_plant = values["material_cost"] / useful if useful else 0
            production.step_nursery_overhead_per_plant = values["overhead_cost"] / useful if useful else 0
            production.step_nursery_personnel_per_plant = (
                sum(orders.mapped("step_nursery_personnel_cost")) / useful if useful else 0
            )
            production.step_nursery_machine_per_plant = (
                sum(orders.mapped("step_nursery_machine_cost")) / useful if useful else 0
            )
            production.step_nursery_other_per_plant = (
                sum(orders.mapped("step_nursery_other_cost")) / useful if useful else 0
            )
            production.step_nursery_abnormal_per_plant = -values["abnormal_cost"] / useful if useful else 0
            production.step_nursery_total_per_plant = values.get("unit_cost", 0)

    @api.depends("workorder_ids.step_nursery_total_cost", "workorder_ids.step_nursery_allocated_cost",
                 "workorder_ids.state", "move_raw_ids.step_nursery_actual_material_cost",
                 "step_nursery_batch_allocation_ids.amount", "step_nursery_batch_allocation_ids.allocation_id.run_state")
    def _compute_nursery_actual_total(self):
        for production in self:
            orders = production.workorder_ids.filtered(lambda order: order.state != "cancel")
            moves = production.move_raw_ids - orders.move_raw_ids
            allocations = production.step_nursery_batch_allocation_ids.filtered(lambda line: line.allocation_id.run_state == "done")
            production.step_nursery_unassigned_material_cost = sum(moves.mapped("step_nursery_actual_material_cost"))
            production.step_nursery_unassigned_overhead = sum(allocations.mapped("amount")) - sum(orders.mapped("step_nursery_allocated_cost"))
            production.step_nursery_actual_total = sum(orders.mapped("step_nursery_total_cost")) + (
                production.step_nursery_unassigned_material_cost + production.step_nursery_unassigned_overhead
            )


class NurseryBatchAllocationDetail(models.Model):
    _inherit = "step.nursery.batch.allocation.line"

    step_nursery_allocation_week = fields.Date(related="allocation_id.run_id.week_start", string="Semana")
    step_nursery_allocation_center_id = fields.Many2one(related="allocation_id.center_id", string="Centro de costo")
    step_nursery_ot_share = fields.Monetary(string="Costo asignado a la OT", compute="_compute_nursery_ot_share")

    @api.depends_context("nursery_workorder_id")
    @api.depends("amount", "production_id")
    def _compute_nursery_ot_share(self):
        order = self.env["mrp.workorder"].browse(self.env.context.get("nursery_workorder_id")).exists()
        if order:
            order.check_access("read")
        for line in self:
            line.step_nursery_ot_share = order._nursery_allocation_share(line) if order and order.production_id == line.production_id else 0


class NurseryExpense(models.Model):
    _name = "step.nursery.workorder.expense"
    _description = "Otros costos de una orden de trabajo de vivero"
    _check_company_auto = True
    _order = "date, id"

    workorder_id = fields.Many2one("mrp.workorder", required=True, check_company=True, ondelete="cascade", index=True)
    company_id = fields.Many2one(related="workorder_id.company_id", store=True, index=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    partner_id = fields.Many2one("res.partner", string="Proveedor", check_company=True)
    date = fields.Date(string="Fecha", required=True, default=fields.Date.context_today)
    reference = fields.Char(string="Factura")
    product_id = fields.Many2one("product.product", string="Producto", required=True, check_company=True, ondelete="restrict")
    detail = fields.Char(string="Detalle")
    quantity = fields.Float(string="Cantidad", required=True, default=1, digits="Product Unit of Measure")
    price_unit = fields.Float(string="Unitario", required=True, digits="Product Price")
    amount = fields.Monetary(string="Total", compute="_compute_amount")
    bill_id = fields.Many2one("account.move", string="Factura de proveedor", readonly=True, check_company=True, ondelete="restrict", copy=False)

    @api.depends("quantity", "price_unit")
    def _compute_amount(self):
        for expense in self:
            expense.amount = expense.quantity * expense.price_unit

    @api.onchange("product_id")
    def _onchange_product_id(self):
        self.price_unit = self.product_id.with_company(self.company_id or self.env.company).standard_price

    @api.constrains("workorder_id", "quantity", "price_unit")
    def _check_expense(self):
        for expense in self:
            expense.workorder_id.check_access("write")
            if not expense.workorder_id.step_is_nursery_manufacturing or expense.workorder_id.state in ("done", "cancel"):
                raise ValidationError(_("Seleccione una OT de vivero abierta."))
            if not isfinite(expense.quantity) or not isfinite(expense.price_unit) or expense.quantity <= 0 or expense.price_unit < 0:
                raise ValidationError(_("Indique cantidad positiva y costo unitario no negativo."))

    @api.model_create_multi
    def create(self, vals_list):
        if any("bill_id" in vals for vals in vals_list):
            raise AccessError(_("Abra la factura desde la acción del gasto."))
        return super().create(vals_list)

    def write(self, vals):
        self._check_expense()
        if {"workorder_id", "bill_id"} & vals.keys() or self.filtered("bill_id"):
            raise UserError(_("Corrija los gastos vinculados desde su factura."))
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_expenses(self):
        self._check_expense()
        if self.filtered("bill_id"):
            raise UserError(_("No se puede eliminar un gasto con factura vinculada."))

    def action_open_vendor_bill(self):
        self.ensure_one()
        self.check_access("write")
        if not self.env.user.has_group("account.group_account_invoice"):
            raise AccessError(_("Se requiere permiso de facturación de proveedores."))
        if not self.partner_id or not self.reference:
            raise UserError(_("Indique proveedor y folio de la factura."))
        key = "%s:%s:%s" % (self.company_id.id, self.partner_id.commercial_partner_id.id, self.reference.strip().casefold())
        self.env.cr.execute("SELECT pg_advisory_xact_lock(hashtext(%s), hashtext(%s))", (self._name, key))
        self.invalidate_recordset(["bill_id"])
        bill = self.bill_id
        if not bill:
            self._check_expense()
            bills = self.env["account.move"].with_company(self.company_id)
            existing = bills.search_count([
                ("company_id", "=", self.company_id.id), ("commercial_partner_id", "=", self.partner_id.commercial_partner_id.id),
                ("move_type", "=", "in_invoice"), ("ref", "=", self.reference.strip()), ("state", "!=", "cancel"),
            ])
            if existing:
                raise UserError(_("Ya existe una factura con este proveedor y folio. Revise Facturas de proveedor."))
            expenses = self.search([
                ("workorder_id", "=", self.workorder_id.id), ("partner_id", "=", self.partner_id.id),
                ("reference", "=", self.reference), ("date", "=", self.date), ("bill_id", "=", False),
            ])
            bill = bills.create({
                "move_type": "in_invoice", "company_id": self.company_id.id, "partner_id": self.partner_id.id,
                "invoice_date": self.date, "ref": self.reference.strip(), "invoice_origin": self.workorder_id.step_nursery_reference,
                "currency_id": self.currency_id.id,
                "invoice_line_ids": [Command.create({
                    "product_id": expense.product_id.id, "name": expense.detail or expense.product_id.display_name,
                    "quantity": expense.quantity, "price_unit": expense.price_unit,
                }) for expense in expenses],
            })
            super(NurseryExpense, expenses).write({"bill_id": bill.id})
        bill.check_access("read")
        return {"type": "ir.actions.act_window", "res_model": "account.move", "res_id": bill.id, "view_mode": "form", "target": "current"}
