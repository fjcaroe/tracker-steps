from collections import defaultdict
from datetime import datetime, timedelta, timezone
from math import ceil
from zoneinfo import ZoneInfo

from odoo import _, api, Command, fields, models
from odoo.tools import float_compare
from odoo.exceptions import UserError, ValidationError


_SCHEDULE_COMPUTE = object()


class NurserySpecies(models.Model):
    _inherit = "step.especie"

    group_especie = fields.Selection(
        selection_add=[("hortalizas", "Hortalizas")],
        ondelete={"hortalizas": lambda crops: crops.write({"group_especie": "exo"})},
    )

    step_nursery_equivalent_species_id = fields.Many2one(
        "step.especie", string="Especie comercial equivalente", ondelete="restrict",
        help="Vincula registros históricos de la misma especie para el programa de ventas.",
    )

    @api.constrains("step_nursery_equivalent_species_id", "company_ids")
    def _check_nursery_equivalent_species(self):
        for species in self.filtered("step_nursery_equivalent_species_id"):
            equivalent = species.step_nursery_equivalent_species_id
            if (species == equivalent or equivalent.step_nursery_equivalent_species_id
                    or species.company_ids != equivalent.company_ids
                    or self.search_count([("step_nursery_equivalent_species_id", "=", species.id)])):
                raise ValidationError(_("Seleccione una especie equivalente principal de las mismas empresas."))

    def _nursery_program_species(self):
        self.ensure_one()
        principal = self.step_nursery_equivalent_species_id or self
        return principal | self.search([("step_nursery_equivalent_species_id", "=", principal.id)])


class NurseryCycle(models.Model):
    _name = "step.nursery.cycle"
    _description = "Parámetros de siembra por especie y temporada"
    _check_company_auto = True

    name = fields.Char(required=True)
    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company)
    species_id = fields.Many2one("step.especie", required=True, check_company=True, ondelete="restrict")
    season_id = fields.Many2one("step.temporada", required=True, check_company=True, ondelete="restrict")
    product_id = fields.Many2one("product.product", string="Producto del ciclo", check_company=True, ondelete="restrict")
    cycle_days = fields.Integer(required=True)
    extra_pct = fields.Float(string="Sobresiembra (%)", required=True, digits=(8, 2))
    tray_id = fields.Many2one("product.product", string="Bandeja retornable", required=True,
                              check_company=True, ondelete="restrict")
    cells_per_tray = fields.Integer(string="Cavidades por bandeja", required=True)
    quantity_basis = fields.Selection(
        [("plants", "Plantines"), ("trays", "Bandejas")], default="plants", required=True,
        string="Unidad comercial y de fabricación",
    )
    seeds_per_tray = fields.Integer(string="Semillas por bandeja según receta")
    chamber_days = fields.Integer(string="Días en cámara")
    growing_days = fields.Integer(string="Días de desarrollo")
    operation_ids = fields.Many2many(
        "mrp.routing.workcenter", "step_nursery_cycle_operation_rel", "cycle_id", "operation_id",
        string="Etapas de la receta", check_company=True,
    )
    _sql_constraints = [
        ("cycle_key", "UNIQUE(company_id, species_id, season_id, tray_id)",
         "Ya hay parámetros para esta especie, temporada y formato de bandeja."),
        ("cycle_bounds", "CHECK(cycle_days > 0 AND cells_per_tray > 0 AND extra_pct BETWEEN 0 AND 100)",
         "El ciclo y las cavidades deben ser positivos; la sobre-siembra debe estar entre 0 y 100 %."),
    ]


    @api.onchange("tray_id")
    def _onchange_tray_cavities(self):
        if self.tray_id.step_nursery_tray_cells:
            self.cells_per_tray = self.tray_id.step_nursery_tray_cells

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            tray = self.env["product.product"].browse(vals.get("tray_id"))
            if tray.step_nursery_tray_cells:
                vals.setdefault("cells_per_tray", tray.step_nursery_tray_cells)
        return super().create(vals_list)

    @api.constrains("operation_ids")
    def _check_operations(self):
        for cycle in self:
            if len(cycle.operation_ids.bom_id) > 1 or any(not stage.bom_id for stage in cycle.operation_ids):
                raise ValidationError(_("Seleccione etapas de una misma receta."))


class NurseryOperation(models.Model):
    _inherit = "mrp.routing.workcenter"

    step_nursery_days = fields.Integer(string="Días", help="Duración en días corridos para el plan de siembra.")
    _sql_constraints = [
        ("step_nursery_nonnegative_days", "CHECK(step_nursery_days >= 0)", "Los días no pueden ser negativos."),
    ]


class NurseryPartner(models.Model):
    _inherit = "res.partner"

    step_nursery_customer_type = fields.Selection(
        [("institutional", "Institucional"), ("third_party", "Tercero")],
        string="Tipo de cliente", company_dependent=True,
    )


class NurseryPlanStage(models.Model):
    _name = "step.nursery.plan.stage"
    _description = "Calendario de etapa de siembra"
    _order = "sequence, id"
    _check_company_auto = True

    plan_id = fields.Many2one("step.nursery.plan", required=True, ondelete="cascade", index=True)
    company_id = fields.Many2one(related="plan_id.company_id", store=True, index=True)
    operation_id = fields.Many2one("mrp.routing.workcenter", string="Etapa de la receta", required=True,
                                   check_company=True, ondelete="restrict")
    workcenter_id = fields.Many2one(related="operation_id.workcenter_id", string="Centro de trabajo")
    sequence = fields.Integer(required=True)
    days = fields.Integer(string="Días", required=True)
    start_date = fields.Date(string="Inicio", required=True)
    end_date = fields.Date(string="Término inclusive", required=True)
    _sql_constraints = [
        ("one_operation", "UNIQUE(plan_id, operation_id)", "La etapa ya está incluida en el plan."),
        ("valid_dates", "CHECK(days > 0 AND end_date - start_date = days - 1)", "Revise las fechas de la etapa."),
    ]

    @api.model_create_multi
    def create(self, vals_list):
        if self.env.context.get("step_nursery_schedule") is not _SCHEDULE_COMPUTE:
            raise UserError(_("Genere las etapas desde el plan de siembra."))
        return super().create(vals_list)

    def write(self, vals):
        raise UserError(_("Las etapas se vuelven a calcular desde el plan de siembra."))

    @api.ondelete(at_uninstall=False)
    def _unlink_schedule(self):
        if self.env.context.get("step_nursery_schedule") is not _SCHEDULE_COMPUTE:
            raise UserError(_("Elimine las etapas desde su plan de siembra."))

    @api.constrains("plan_id", "operation_id")
    def _check_recipe(self):
        if any(stage.operation_id.bom_id != stage.plan_id.bom_id for stage in self):
            raise ValidationError(_("La etapa debe pertenecer a la receta del plan."))


class NurseryPlan(models.Model):
    _name = "step.nursery.plan"
    _description = "Plan de siembra por pedido o programa de ventas"
    _rec_name = "sale_line_id"
    _order = "sowing_at, id"
    _check_company_auto = True

    sale_line_id = fields.Many2one("sale.order.line", string="Línea de venta",
                                    check_company=True, ondelete="restrict", index=True)
    program_line_id = fields.Many2one("step.nursery.sales.program.line", string="Semana del programa de ventas",
                                      check_company=True, ondelete="restrict", index=True)
    company_id = fields.Many2one("res.company", compute="_compute_source", store=True, index=True)
    order_id = fields.Many2one(related="sale_line_id.order_id", string="Pedido")
    order_state = fields.Selection([("draft", "Presupuesto"), ("sent", "Enviado"), ("sale", "Confirmado / Vigente"),
                                    ("done", "Terminado"), ("cancel", "Cancelado")], string="Estado del origen",
                                    compute="_compute_source", store=True, index=True)
    order_ref = fields.Char(string="Referencia del origen", compute="_compute_source", store=True)
    product_id = fields.Many2one("product.product", compute="_compute_source", store=True)
    partner_id = fields.Many2one("res.partner", compute="_compute_source", store=True)
    cycle_id = fields.Many2one("step.nursery.cycle", string="Ciclo de siembra", required=True,
                               check_company=True, ondelete="restrict")
    promised_at = fields.Datetime(string="Entrega comprometida", required=True)
    sowing_at = fields.Datetime(string="Siembra calculada", compute="_compute_targets", store=True)
    promised_units = fields.Integer(string="Plantines vendidos", compute="_compute_targets", store=True)
    step_nursery_generic_allocated_qty = fields.Float(related="sale_line_id.step_nursery_generic_allocated_qty", string="Unidades del pedido asignadas de producción genérica")
    sowing_units = fields.Integer(string="Plantines a sembrar", compute="_compute_targets", store=True)
    tray_count = fields.Integer(string="Bandejas previstas", compute="_compute_targets", store=True)
    bom_id = fields.Many2one("mrp.bom", string="Receta", required=True, check_company=True, ondelete="restrict")
    production_id = fields.Many2one("mrp.production", string="Orden de producción",
                                     check_company=True, ondelete="restrict", readonly=True, copy=False)
    stage_ids = fields.One2many("step.nursery.plan.stage", "plan_id", string="Etapas planificadas", copy=False)
    slot_ids = fields.One2many("step.nursery.slot", "plan_id", string="Ocupación por etapa")
    chamber_id = fields.Many2one("stock.location", string="Cámara de germinación", check_company=True)
    greenhouse_id = fields.Many2one("stock.location", string="Invernadero de desarrollo", check_company=True)
    available_bench_ids = fields.Many2many("stock.location", compute="_compute_available_benches")
    bench_id = fields.Many2one(
        "stock.location", string="Ubicación de desarrollo", check_company=True, ondelete="restrict",
        help="Ubicación definida en la hoja Ubicaciones del invernadero. Se aplica a las nuevas reservas de desarrollo.",
    )

    @api.depends("sale_line_id.company_id", "sale_line_id.product_id", "sale_line_id.order_id.state",
                 "sale_line_id.order_id.partner_id", "sale_line_id.order_id.client_order_ref", "program_line_id.company_id",
                 "program_line_id.product_id", "program_line_id.program_id.state", "program_line_id.program_id.series_code",
                 "program_line_id.program_id.partner_id", "production_id.state")
    def _compute_source(self):
        for plan in self:
            if plan.program_line_id:
                program = plan.program_line_id.program_id
                plan.company_id = program.company_id
                plan.product_id = plan.program_line_id.product_id
                plan.partner_id = program.partner_id
                plan.order_ref = program.series_code
                if program.state == "current" or (program.state == "replaced" and plan.production_id and plan.production_id.state != "cancel"):
                    plan.order_state = "sale"
                else:
                    plan.order_state = "cancel" if program.state == "replaced" else "draft"
            else:
                plan.company_id = plan.sale_line_id.company_id
                plan.product_id = plan.sale_line_id.product_id
                plan.partner_id = plan.sale_line_id.order_id.partner_id
                plan.order_ref = plan.sale_line_id.order_id.client_order_ref
                plan.order_state = plan.sale_line_id.order_id.state

    @api.depends("sale_line_id.display_name", "program_line_id.display_name")
    def _compute_display_name(self):
        for plan in self:
            plan.display_name = (plan.sale_line_id.display_name or plan.program_line_id.display_name or _("Plan de siembra"))

    @api.depends("greenhouse_id.child_ids", "greenhouse_id.child_ids.active",
                 "greenhouse_id.child_ids.usage", "greenhouse_id.child_ids.company_id")
    def _compute_available_benches(self):
        for plan in self:
            plan.available_bench_ids = plan.greenhouse_id._nursery_sector_children()

    @api.onchange("greenhouse_id")
    def _onchange_greenhouse_bench(self):
        if self.bench_id and self.bench_id.location_id != self.greenhouse_id:
            self.bench_id = False

    @api.constrains("greenhouse_id", "bench_id", "company_id")
    def _check_greenhouse_bench(self):
        for plan in self:
            if plan.bench_id and (
                plan.bench_id.location_id != plan.greenhouse_id or plan.bench_id.usage != "internal"
                or plan.bench_id.company_id != plan.company_id
            ):
                raise ValidationError(_("Seleccione un mesón interno del invernadero y de la misma empresa."))

    _sql_constraints = [
        ("sale_line_key", "UNIQUE(sale_line_id)", "Esta línea ya tiene un plan de siembra."),
        ("program_line_key", "UNIQUE(program_line_id)", "Esta semana del programa ya tiene un plan de siembra."),
        ("one_plan_source", "CHECK((sale_line_id IS NOT NULL) <> (program_line_id IS NOT NULL))", "Seleccione un pedido o una semana del programa."),
    ]

    @api.model
    def get_nursery_overview(self):
        domain = [
            ("company_id", "=", self.env.company.id), ("order_state", "!=", "cancel"),
            "|", ("production_id", "=", False), ("production_id.state", "not in", ["done", "cancel"]),
        ]
        count, trays = self._read_group(domain, aggregates=["__count", "tray_count:sum"])[0]
        return {
            "plans": count,
            "trays": trays or 0,
            "without_production": self.search_count(domain + [("production_id", "=", False)]),
            "can_see_stock": self.env.user.has_group("stock.group_stock_user"),
        }

    @api.onchange("sale_line_id")
    def _onchange_sale_line(self):
        if self.sale_line_id:
            self.program_line_id = False
            self.promised_at = self.sale_line_id.order_id.commitment_date or False

    @api.onchange("program_line_id")
    def _onchange_program_line(self):
        if self.program_line_id:
            self.sale_line_id = False
            self.cycle_id = self.program_line_id.cycle_id
            self.promised_at = self._program_delivery()

    def _program_delivery(self):
        self.ensure_one()
        return (datetime.combine(self.program_line_id.week_start, datetime.min.time().replace(hour=12),
                                 ZoneInfo("America/Santiago")).astimezone(timezone.utc).replace(tzinfo=None)) if self.program_line_id.week_start else False

    @api.depends("sale_line_id.product_uom_qty", "sale_line_id.product_uom", "sale_line_id.step_nursery_generic_allocated_qty",
                 "program_line_id.tray_qty", "program_line_id.plant_qty",
                 "promised_at", "cycle_id.cycle_days", "cycle_id.extra_pct", "cycle_id.cells_per_tray",
                 "cycle_id.quantity_basis", "cycle_id.seeds_per_tray", "stage_ids.start_date")
    def _compute_targets(self):
        unit = self.env.ref("uom.product_uom_unit")
        for plan in self:
            plan.sowing_at = plan.promised_at - timedelta(days=plan.cycle_id.cycle_days) if plan.promised_at else False
            if plan.promised_at and plan.stage_ids:
                calendar = ZoneInfo("America/Santiago")
                delivery = fields.Datetime.context_timestamp(plan.with_context(tz=calendar.key), plan.promised_at)
                opening = datetime.combine(min(plan.stage_ids.mapped("start_date")), delivery.time(), calendar)
                plan.sowing_at = opening.astimezone(timezone.utc).replace(tzinfo=None)
            ordered = 0
            if plan.sale_line_id.product_uom.category_id == unit.category_id:
                ordered = plan.sale_line_id.product_uom._compute_quantity(
                    plan.sale_line_id.product_uom_qty, unit, round=False)
            if plan.program_line_id:
                ordered = plan.program_line_id.tray_qty if plan.cycle_id.quantity_basis == "trays" else plan.program_line_id.plant_qty
            quantity = ceil(round(max(0, ordered), 6))
            allocated = plan.sale_line_id.product_uom._compute_quantity(
                plan.sale_line_id.step_nursery_generic_allocated_qty, unit, round=False) if plan.sale_line_id and ordered else 0
            remaining = ceil(round(max(0, ordered - allocated), 6))
            cycle = plan.cycle_id
            if cycle.quantity_basis == "trays":
                plan.tray_count = remaining
                plan.promised_units = quantity * cycle.cells_per_tray
                plan.sowing_units = remaining * (cycle.seeds_per_tray or cycle.cells_per_tray)
            else:
                plan.promised_units = quantity
                required = ceil(round(remaining * (1 + cycle.extra_pct / 100), 6))
                plan.tray_count = ceil(required / cycle.cells_per_tray) if cycle.cells_per_tray else 0
                plan.sowing_units = plan.tray_count * cycle.cells_per_tray

    @api.constrains("sale_line_id", "program_line_id", "cycle_id", "bom_id", "promised_at")
    def _check_recipe(self):
        unit = self.env.ref("uom.product_uom_unit")
        for plan in self:
            if plan.program_line_id:
                line = plan.program_line_id
                if (not line.program_id.generic or line.tray_qty <= 0 or plan.cycle_id != line.cycle_id
                        or plan.product_id.uom_id.category_id != unit.category_id):
                    raise ValidationError(_("Seleccione una semana genérica con bandejas, producto y ciclo compatibles."))
                delivery = fields.Datetime.context_timestamp(plan.with_context(tz="America/Santiago"), plan.promised_at).date()
                if not line.week_start <= delivery <= line.week_end:
                    raise ValidationError(_("La entrega del plan debe estar dentro de la semana del programa."))
            elif (not plan.product_id or plan.sale_line_id.display_type
                    or plan.sale_line_id.product_uom.category_id != unit.category_id
                    or plan.sale_line_id.product_uom_qty <= 0):
                raise ValidationError(_("Seleccione una línea de plantines con cantidad positiva en unidades."))
            if (plan.bom_id.type != "normal" or plan.bom_id.product_tmpl_id != plan.product_id.product_tmpl_id
                    or (plan.bom_id.product_id and plan.bom_id.product_id != plan.product_id)):
                raise ValidationError(_("La receta debe fabricar el producto de la línea de venta."))

    @api.model_create_multi
    def create(self, values_list):
        if self.env.context.get("default_production_id") or any(vals.get("production_id") for vals in values_list):
            raise UserError(_("Genere la orden desde el plan de siembra."))
        for vals in values_list:
            if not vals.get("sale_line_id") and self.env.context.get("default_program_line_id"):
                vals.setdefault("program_line_id", self.env.context["default_program_line_id"])
            if vals.get("program_line_id"):
                line = self.env["step.nursery.sales.program.line"].browse(vals["program_line_id"])
                line.check_access("read")
                line._check_plan_source()
                line.program_id._lock_series()
                previous = self.search_count([("program_line_id.program_id.series_code", "=", line.program_id.series_code),
                    ("program_line_id.company_id", "=", line.company_id.id), ("program_line_id.product_id", "=", line.product_id.id),
                    ("program_line_id.week_start", "=", line.week_start), ("order_state", "!=", "cancel")])
                if previous:
                    raise UserError(_("Ya existe un plan activo de esta semana del programa. Revise la versión anterior."))
                vals.setdefault("cycle_id", line.cycle_id.id)
                draft = self.new({"program_line_id": line.id})
                vals.setdefault("promised_at", draft._program_delivery())
            else:
                line = self.env["sale.order.line"].browse(vals.get("sale_line_id"))
                line.check_access("read")
                if line.order_id.commitment_date:
                    vals.setdefault("promised_at", line.order_id.commitment_date)
        for vals in values_list:
            vals.pop("stage_ids", None)
        plans = super().create(values_list)
        plans.filtered("cycle_id.operation_ids")._schedule_stages()
        return plans

    @api.onchange("cycle_id", "bom_id", "promised_at")
    def _onchange_schedule_stages(self):
        if not self.production_id and not self.slot_ids:
            self.stage_ids = self._stage_values(strict=False)

    def _stage_values(self, strict=True):
        self.ensure_one()
        operations = self.cycle_id.operation_ids.sorted(lambda operation: (operation.sequence, operation.id))
        if not operations or not self.promised_at:
            return [Command.clear()]
        if operations.bom_id != self.bom_id or any(not stage.step_nursery_days for stage in operations):
            if strict:
                raise UserError(_("Use la receta del ciclo y configure días positivos en todas sus etapas."))
            return [Command.clear()]
        end = fields.Datetime.context_timestamp(self.with_context(tz="America/Santiago"), self.promised_at).date()
        lines = []
        for operation in reversed(operations):
            days = operation.step_nursery_days
            start = end - timedelta(days=days - 1)
            lines.append(Command.create({
                "operation_id": operation.id, "sequence": operation.sequence, "days": days,
                "start_date": start, "end_date": end,
            }))
            end = start - timedelta(days=1)
        return [Command.clear(), *reversed(lines)]

    def _schedule_stages(self):
        for plan in self:
            # The child rows are owned by the calculated plan, not edited independently.
            # Check the plan access before replacing its derived rows.
            plan.check_access("write")
            ops = plan._stage_values()
            super(NurseryPlan, plan.with_context(step_nursery_schedule=_SCHEDULE_COMPUTE)).write({"stage_ids": ops})

    def action_schedule_stages(self):
        self.ensure_one()
        self.check_access("write")
        self.env.cr.execute("SELECT id FROM step_nursery_plan WHERE id = %s FOR UPDATE", (self.id,))
        self.invalidate_recordset(["production_id", "slot_ids", "cycle_id", "bom_id", "promised_at", "stage_ids"])
        if self.production_id or self.slot_ids:
            raise UserError(_("El plan ya tiene una reserva o una orden. Conserve su calendario vigente."))
        if not self.cycle_id.operation_ids:
            raise UserError(_("Configure las etapas de la receta en el ciclo de siembra."))
        self._schedule_stages()
        return True

    def write(self, vals):
        if "program_line_id" in vals and self.filtered(lambda plan: plan.program_line_id.id != vals["program_line_id"]):
            raise UserError(_("El plan conserva su línea de programa; cree un plan nuevo si cambia el origen."))
        scheduling_fields = {"sale_line_id", "program_line_id", "cycle_id", "bom_id", "promised_at"}
        changes_schedule = bool(scheduling_fields & vals.keys())
        if {"production_id", "stage_ids"} & vals.keys() or (changes_schedule and self.filtered("production_id")):
            raise UserError(_("El plan conserva su pedido, ciclo y receta después de crear la orden."))
        if changes_schedule and self.filtered(lambda plan: plan.stage_ids and plan.slot_ids):
            raise UserError(_("Retire las reservas de ocupación antes de volver a calcular las etapas."))
        result = super().write(vals)
        if changes_schedule:
            self.filtered(lambda plan: plan.stage_ids or plan.cycle_id.operation_ids)._schedule_stages()
        return result

    def action_create_production(self):
        self.ensure_one()
        self.check_access("write")
        (self.program_line_id or self.sale_line_id).check_access("read")
        self.env.cr.execute("SELECT id FROM step_nursery_plan WHERE id = %s FOR UPDATE", (self.id,))
        self.invalidate_recordset(["production_id"])
        if self.production_id:
            return self._production_action()
        if self.program_line_id:
            self.program_line_id._check_plan_source()
        elif self.sale_line_id.order_id.state != "sale":
            raise UserError(_("Confirme el pedido antes de crear la orden de siembra."))
        self._check_recipe()
        if not self.sowing_units or not self.sowing_at:
            raise UserError(_("Revise el ciclo, las unidades y la fecha de entrega."))
        unit = self.env.ref("uom.product_uom_unit")
        order = self.sale_line_id.order_id
        program = self.program_line_id.program_id
        picking_type = (program.warehouse_id or order.warehouse_id).manu_type_id
        if not picking_type:
            raise UserError(_("Configure un tipo de fabricación en la bodega del pedido."))
        manufacturing_quantity = self.tray_count if self.cycle_id.quantity_basis == "trays" else self.sowing_units
        start = self.sowing_at
        chamber_slots = self.slot_ids.filtered(lambda slot: slot.location_id == self.chamber_id)
        if chamber_slots:
            calendar = ZoneInfo("America/Santiago")
            local = start.replace(tzinfo=timezone.utc).astimezone(calendar)
            day = min(chamber_slots.mapped("start_date"))
            start = datetime.combine(day, local.time(), calendar).astimezone(timezone.utc).replace(tzinfo=None)
        productions = self.env["mrp.production"].with_company(self.company_id)
        existing = productions
        if self.sale_line_id:
            existing = productions.search([
                ("sale_line_id", "=", self.sale_line_id.id), ("company_id", "=", self.company_id.id),
                ("product_id", "=", self.product_id.id), ("state", "!=", "cancel"),
            ])
            # Stock rules can create the manufacturing order without copying the
            # sale line. In that case the native move chain still owns the demand.
            demand = self.sale_line_id.move_ids.filtered(lambda move: move.state != "cancel" and not move.origin_returned_move_id)
            upstream = demand.browse(list(demand._rollup_move_origs()))
            connected = upstream.created_production_id | upstream.production_id
            existing |= connected.filtered(lambda mo: mo.company_id == self.company_id
                                           and mo.product_id == self.product_id and mo.state != "cancel")
        if existing:
            planned = sum(mo.product_uom_id._compute_quantity(mo.product_qty, unit, round=False) for mo in existing)
            if (len(existing) != 1 or existing.bom_id != self.bom_id
                or (existing.sale_line_id and existing.sale_line_id != self.sale_line_id) or float_compare(
                planned, manufacturing_quantity, precision_rounding=unit.rounding,
            )):
                raise UserError(_("Revise las órdenes generadas por abastecimiento para esta línea antes de crear otra."))
            if not existing.sale_line_id:
                existing.sale_line_id = self.sale_line_id
            if chamber_slots and existing.state in ("draft", "confirmed") and existing.date_start != start:
                existing.date_start = start
            super(NurseryPlan, self).write({"production_id": existing.id})
            return self._production_action()
        native = productions.create({
            "company_id": self.company_id.id,
            "product_id": self.product_id.id,
            "product_uom_id": self.product_id.uom_id.id,
            "product_qty": unit._compute_quantity(manufacturing_quantity, self.product_id.uom_id, round=False),
            "sale_line_id": self.sale_line_id.id,
            "bom_id": self.bom_id.id,
            "picking_type_id": picking_type.id,
            "origin": self.program_line_id.display_name if program else order.name,
            "step_nursery_order": bool(program),
            "date_start": start,
            "date_deadline": self.promised_at,
        })
        super(NurseryPlan, self).write({"production_id": native.id})
        return self._production_action()

    def action_reserve_capacity(self):
        self.ensure_one()
        self.check_access("write")
        if self.order_state != "sale" or not self.sowing_at:
            raise UserError(_("Confirme el pedido y su fecha antes de reservar capacidad."))
        cycle = self.cycle_id
        chamber, greenhouse = self.chamber_id, self.greenhouse_id
        locations = chamber | greenhouse
        if (len(locations) != 2 or cycle.chamber_days <= 0 or cycle.growing_days <= 0
                or any(loc.company_id != self.company_id or loc.usage != "internal"
                       or not loc.step_nursery_tray_capacity for loc in locations)):
            raise UserError(_("Seleccione dos ubicaciones internas de la empresa con capacidad y duración por etapa."))
        self.env.cr.execute("SELECT id FROM step_nursery_plan WHERE id = %s FOR UPDATE", (self.id,))
        self.env.cr.execute(
            "SELECT id FROM stock_location WHERE id IN %s ORDER BY id FOR UPDATE", (tuple(locations.ids),),
        )
        self.invalidate_recordset(["slot_ids"])
        if self.slot_ids:
            return True
        if not self.tray_count:
            raise UserError(_("La reserva requiere una cantidad positiva de bandejas."))

        latest = fields.Datetime.context_timestamp(self.with_context(tz="America/Santiago"), self.sowing_at).date()
        today = fields.Date.context_today(self.with_context(tz="America/Santiago"))
        earliest = max(today, latest - timedelta(days=120))
        if latest < earliest:
            raise UserError(_("La fecha comprometida exige una siembra anterior a hoy. Revise el plazo."))
        last = latest + timedelta(days=cycle.chamber_days + cycle.growing_days - 1)
        reservations = self.env["step.nursery.slot"].search([
            ("location_id", "in", locations.ids), ("start_date", "<=", last), ("end_date", ">=", earliest),
            ("plan_id.order_state", "!=", "cancel"),
            "|", ("plan_id.production_id", "=", False),
            ("plan_id.production_id.state", "not in", ("cancel", "done")),
        ])
        occupied = defaultdict(int)
        for slot in reservations:
            start, end = max(earliest, slot.start_date), min(last, slot.end_date)
            for index in range((end - start).days + 1):
                occupied[(slot.location_id.id, start + timedelta(days=index))] += slot.trays

        batches = []
        remaining = self.tray_count
        for offset in range((latest - earliest).days + 1):
            start = latest - timedelta(days=offset)
            stages = (
                (chamber, start, cycle.chamber_days),
                (greenhouse, start + timedelta(days=cycle.chamber_days), cycle.growing_days),
            )
            free = min(
                loc.step_nursery_tray_capacity - occupied[(loc.id, date + timedelta(days=index))]
                for loc, date, duration in stages for index in range(duration)
            )
            quantity = min(remaining, free)
            if quantity <= 0:
                continue
            for loc, date, duration in stages:
                for index in range(duration):
                    occupied[(loc.id, date + timedelta(days=index))] += quantity
                batches.append({
                    "plan_id": self.id, "location_id": loc.id, "start_date": date,
                    "end_date": date + timedelta(days=duration - 1), "trays": quantity,
                    "bench_id": self.bench_id.id if loc == greenhouse else False,
                })
            remaining -= quantity
            if not remaining:
                break
        if remaining:
            raise UserError(_("Falta capacidad para %s bandejas en los 120 días anteriores a la siembra.", remaining))
        self.env["step.nursery.slot"].create(batches)
        return True

    def _production_action(self):
        self.production_id.check_access("read")
        return {"type": "ir.actions.act_window", "name": _("Orden de siembra"),
                "res_model": "mrp.production", "res_id": self.production_id.id,
                "view_mode": "form", "target": "current"}


class StockLocation(models.Model):
    _inherit = "stock.location"

    step_nursery_sector_number = fields.Integer(string="Número de ubicación", copy=False)
    step_nursery_parent_capacity = fields.Integer(related="location_id.step_nursery_tray_capacity")

    def _nursery_sector_children(self):
        """Use exactly the internal locations of the nursery's Ubicaciones sheet."""
        return self.child_ids.filtered(
            lambda child: child.active and child.usage == "internal"
            and child.company_id == child.location_id.company_id)

    @api.model_create_multi
    def create(self, vals_list):
        parent_ids = {vals.get("location_id") for vals in vals_list if vals.get("location_id")}
        parents = self.browse(sorted(parent_ids)).filtered("step_nursery_tray_capacity")
        if parents:
            self.env.cr.execute("SELECT id FROM stock_location WHERE id IN %s ORDER BY id FOR UPDATE", (tuple(sorted(parents.ids)),))
            parents.invalidate_recordset(["child_ids"])
            next_number = {parent.id: max(parent.with_context(active_test=False).child_ids.mapped("step_nursery_sector_number"), default=0)
                           for parent in parents}
            for vals in vals_list:
                parent_id = vals.get("location_id")
                if parent_id in next_number and vals.get("usage", "internal") == "internal":
                    if not vals.get("step_nursery_sector_number"):
                        vals["step_nursery_sector_number"] = next_number[parent_id] + 1
                    next_number[parent_id] = max(next_number[parent_id], vals["step_nursery_sector_number"])
        return super().create(vals_list)

    step_nursery_capacity_stage = fields.Selection(
        [("germination", "Germinación"), ("grow", "Desarrollo")], string="Etapa de capacidad de vivero",
        help="Defina la etapa cuando no pueda deducirse de los planes de siembra o de la ubicación.",
    )
    step_nursery_tray_capacity = fields.Integer(string="Capacidad de vivero (bandejas)")
    step_nursery_area_m2 = fields.Float(
        string="Metros cuadrados", digits=(16, 2),
        help="Superficie de la nave o mesón, expresada en m².",
    )
    _sql_constraints = [
        ("step_nursery_sector_number_nonnegative", "CHECK(step_nursery_sector_number >= 0)",
         "El número de ubicación no puede ser negativo."),
        ("step_nursery_nonnegative_capacity", "CHECK(step_nursery_tray_capacity >= 0)",
         "La capacidad de bandejas no puede ser negativa."),
        ("step_nursery_nonnegative_area", "CHECK(step_nursery_area_m2 >= 0)",
         "La superficie en metros cuadrados no puede ser negativa."),
    ]


class NurserySlot(models.Model):
    _name = "step.nursery.slot"
    _description = "Ocupación prevista de vivero"
    _rec_name = "location_id"
    _order = "start_date, location_id, id"
    _check_company_auto = True

    plan_id = fields.Many2one("step.nursery.plan", string="Siembra", required=True, ondelete="cascade",
                              check_company=True, index=True)
    company_id = fields.Many2one(related="plan_id.company_id", store=True, index=True)
    location_id = fields.Many2one("stock.location", string="Nave o mesón", required=True,
                                   check_company=True, ondelete="restrict", index=True)
    available_bench_ids = fields.Many2many("stock.location", compute="_compute_available_benches")
    bench_id = fields.Many2one(
        "stock.location", string="Ubicación", check_company=True, ondelete="restrict", index=True,
        help="Ubicación de la hoja Ubicaciones de la nave en que ocupa espacio este lote.",
    )
    operation_id = fields.Many2one("mrp.routing.workcenter", string="Etapa de la receta", ondelete="restrict")
    start_date = fields.Date(string="Inicio", required=True)
    end_date = fields.Date(string="Término inclusive", required=True)
    trays = fields.Integer(string="Bandejas", required=True)
    peak_trays = fields.Integer(string="Ocupación máxima en el intervalo", compute="_compute_peak")
    over_capacity = fields.Boolean(string="Sobrecupo", compute="_compute_peak")
    _sql_constraints = [
        ("slot_values", "CHECK(start_date <= end_date AND trays > 0)",
         "Indique un intervalo válido y una cantidad positiva de bandejas."),
    ]

    @api.depends("location_id.child_ids", "location_id.child_ids.active",
                 "location_id.child_ids.usage", "location_id.child_ids.company_id")
    def _compute_available_benches(self):
        for slot in self:
            slot.available_bench_ids = slot.location_id._nursery_sector_children()

    @api.onchange("location_id")
    def _onchange_location_bench(self):
        if self.bench_id.location_id != self.location_id:
            self.bench_id = False
        if not self.bench_id and self.plan_id.greenhouse_id == self.location_id:
            self.bench_id = self.plan_id.bench_id

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            plan = self.env["step.nursery.plan"].browse(vals.get("plan_id"))
            if plan and vals.get("location_id") == plan.greenhouse_id.id:
                vals.setdefault("bench_id", plan.bench_id.id)
        return super().create(vals_list)

    @api.constrains("operation_id", "location_id", "plan_id", "bench_id")
    def _check_stage(self):
        for slot in self:
            if slot.location_id.usage != "internal" or not slot.location_id.step_nursery_tray_capacity:
                raise ValidationError(_("La ubicación debe ser interna y tener capacidad de bandejas configurada."))
            if slot.bench_id and (
                slot.bench_id.location_id != slot.location_id or slot.bench_id.usage != "internal"
                or slot.bench_id.company_id != slot.company_id
            ):
                raise ValidationError(_("El mesón debe pertenecer a la nave seleccionada y a la misma empresa."))
            if slot.operation_id and slot.operation_id.bom_id != slot.plan_id.bom_id:
                raise ValidationError(_("Seleccione una etapa de la receta de este plan."))

    def _compute_peak(self):
        for slot in self:
            slot.peak_trays = 0
            slot.over_capacity = False
            if not slot.location_id or not slot.start_date or not slot.end_date or not slot.company_id:
                continue
            others = self.search([
                ("id", "!=", slot._origin.id), ("company_id", "=", slot.company_id.id),
                ("location_id", "=", slot.location_id.id), ("start_date", "<=", slot.end_date),
                ("end_date", ">=", slot.start_date), ("plan_id.order_state", "!=", "cancel"),
                "|", ("plan_id.production_id", "=", False),
                ("plan_id.production_id.state", "not in", ["cancel", "done"]),
            ])
            events = defaultdict(int)
            for start, end, trays in [(r.start_date, r.end_date, r.trays) for r in others] + [
                (slot.start_date, slot.end_date, slot.trays),
            ]:
                events[max(start, slot.start_date)] += trays
                if end < slot.end_date:
                    events[end + timedelta(days=1)] -= trays
            running = peak = 0
            for day in sorted(events):
                running += events[day]
                peak = max(peak, running)
            slot.peak_trays = peak
            slot.over_capacity = peak > slot.location_id.step_nursery_tray_capacity
