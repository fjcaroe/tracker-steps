from collections import defaultdict
from datetime import datetime, timedelta, timezone
from math import ceil
from zoneinfo import ZoneInfo

from odoo import _, api, fields, models
from odoo.tools import float_compare
from odoo.exceptions import UserError, ValidationError


class NurserySpecies(models.Model):
    _inherit = "step.especie"

    group_especie = fields.Selection(
        selection_add=[("hortalizas", "Hortalizas")],
        ondelete={"hortalizas": lambda crops: crops.write({"group_especie": "exo"})},
    )


class NurseryCycle(models.Model):
    _name = "step.nursery.cycle"
    _description = "Parámetros de siembra por especie y temporada"
    _check_company_auto = True

    name = fields.Char(required=True)
    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company)
    species_id = fields.Many2one("step.especie", required=True, check_company=True, ondelete="restrict")
    season_id = fields.Many2one("step.temporada", required=True, check_company=True, ondelete="restrict")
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
    _sql_constraints = [
        ("cycle_key", "UNIQUE(company_id, species_id, season_id, tray_id)",
         "Ya hay parámetros para esta especie, temporada y formato de bandeja."),
        ("cycle_bounds", "CHECK(cycle_days > 0 AND cells_per_tray > 0 AND extra_pct BETWEEN 0 AND 100)",
         "El ciclo y las cavidades deben ser positivos; la sobre-siembra debe estar entre 0 y 100 %."),
    ]


class NurseryPlan(models.Model):
    _name = "step.nursery.plan"
    _description = "Plan de siembra por línea de venta"
    _rec_name = "sale_line_id"
    _order = "sowing_at, id"
    _check_company_auto = True

    sale_line_id = fields.Many2one("sale.order.line", string="Línea de venta", required=True,
                                    check_company=True, ondelete="restrict", index=True)
    company_id = fields.Many2one(related="sale_line_id.company_id", store=True, index=True)
    order_id = fields.Many2one(related="sale_line_id.order_id", string="Pedido")
    order_state = fields.Selection(related="sale_line_id.order_id.state", string="Estado del pedido")
    order_ref = fields.Char(related="sale_line_id.order_id.client_order_ref", string="Referencia del cliente")
    product_id = fields.Many2one(related="sale_line_id.product_id")
    partner_id = fields.Many2one(related="sale_line_id.order_id.partner_id")
    cycle_id = fields.Many2one("step.nursery.cycle", string="Ciclo de siembra", required=True,
                               check_company=True, ondelete="restrict")
    promised_at = fields.Datetime(string="Entrega comprometida", required=True)
    sowing_at = fields.Datetime(string="Siembra calculada", compute="_compute_targets", store=True)
    promised_units = fields.Integer(string="Plantines vendidos", compute="_compute_targets", store=True)
    sowing_units = fields.Integer(string="Plantines a sembrar", compute="_compute_targets", store=True)
    tray_count = fields.Integer(string="Bandejas previstas", compute="_compute_targets", store=True)
    bom_id = fields.Many2one("mrp.bom", string="Receta", required=True, check_company=True, ondelete="restrict")
    production_id = fields.Many2one("mrp.production", string="Orden de producción",
                                     check_company=True, ondelete="restrict", readonly=True, copy=False)
    slot_ids = fields.One2many("step.nursery.slot", "plan_id", string="Ocupación por etapa")
    chamber_id = fields.Many2one("stock.location", string="Cámara de germinación", check_company=True)
    greenhouse_id = fields.Many2one("stock.location", string="Invernadero de desarrollo", check_company=True)

    _sql_constraints = [
        ("sale_line_key", "UNIQUE(sale_line_id)", "Esta línea ya tiene un plan de siembra."),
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
        self.promised_at = self.sale_line_id.order_id.commitment_date or False

    @api.depends("sale_line_id.product_uom_qty", "sale_line_id.product_uom",
                 "promised_at", "cycle_id.cycle_days", "cycle_id.extra_pct", "cycle_id.cells_per_tray",
                 "cycle_id.quantity_basis", "cycle_id.seeds_per_tray")
    def _compute_targets(self):
        unit = self.env.ref("uom.product_uom_unit")
        for plan in self:
            plan.sowing_at = plan.promised_at - timedelta(days=plan.cycle_id.cycle_days) if plan.promised_at else False
            ordered = 0
            if plan.sale_line_id.product_uom.category_id == unit.category_id:
                ordered = plan.sale_line_id.product_uom._compute_quantity(
                    plan.sale_line_id.product_uom_qty, unit, round=False)
            quantity = ceil(round(max(0, ordered), 6))
            cycle = plan.cycle_id
            if cycle.quantity_basis == "trays":
                plan.tray_count = quantity
                plan.promised_units = quantity * cycle.cells_per_tray
                plan.sowing_units = quantity * (cycle.seeds_per_tray or cycle.cells_per_tray)
            else:
                plan.promised_units = quantity
                required = ceil(round(quantity * (1 + cycle.extra_pct / 100), 6))
                plan.tray_count = ceil(required / cycle.cells_per_tray) if cycle.cells_per_tray else 0
                plan.sowing_units = plan.tray_count * cycle.cells_per_tray

    @api.constrains("sale_line_id", "cycle_id", "bom_id", "promised_at")
    def _check_recipe(self):
        unit = self.env.ref("uom.product_uom_unit")
        for plan in self:
            if (not plan.product_id or plan.sale_line_id.display_type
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
            line = self.env["sale.order.line"].browse(vals.get("sale_line_id"))
            line.check_access("read")
            if line.order_id.commitment_date:
                vals.setdefault("promised_at", line.order_id.commitment_date)
        return super().create(values_list)

    def write(self, vals):
        if "production_id" in vals or (
            {"sale_line_id", "cycle_id", "bom_id", "promised_at"} & vals.keys() and self.filtered("production_id")
        ):
            raise UserError(_("El plan conserva su pedido, ciclo y receta después de crear la orden."))
        return super().write(vals)

    def action_create_production(self):
        self.ensure_one()
        self.check_access("write")
        self.sale_line_id.check_access("read")
        self.env.cr.execute("SELECT id FROM step_nursery_plan WHERE id = %s FOR UPDATE", (self.id,))
        self.invalidate_recordset(["production_id"])
        if self.production_id:
            return self._production_action()
        if self.sale_line_id.order_id.state != "sale":
            raise UserError(_("Confirme el pedido antes de crear la orden de siembra."))
        self._check_recipe()
        if not self.sowing_units or not self.sowing_at:
            raise UserError(_("Revise el ciclo, las unidades y la fecha de entrega."))
        unit = self.env.ref("uom.product_uom_unit")
        order = self.sale_line_id.order_id
        picking_type = order.warehouse_id.manu_type_id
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
            "origin": order.name,
            "date_start": start,
            "date_deadline": self.promised_at,
        })
        super(NurseryPlan, self).write({"production_id": native.id})
        return self._production_action()

    def action_reserve_capacity(self):
        self.ensure_one()
        self.check_access("write")
        if self.sale_line_id.order_id.state != "sale" or not self.sowing_at:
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
            ("plan_id.sale_line_id.order_id.state", "!=", "cancel"),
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

    step_nursery_tray_capacity = fields.Integer(string="Capacidad de vivero (bandejas)")
    _sql_constraints = [
        ("step_nursery_nonnegative_capacity", "CHECK(step_nursery_tray_capacity >= 0)",
         "La capacidad de bandejas no puede ser negativa."),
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

    @api.constrains("operation_id", "location_id", "plan_id")
    def _check_stage(self):
        for slot in self:
            if slot.location_id.usage != "internal" or not slot.location_id.step_nursery_tray_capacity:
                raise ValidationError(_("La ubicación debe ser interna y tener capacidad de bandejas configurada."))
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
                ("end_date", ">=", slot.start_date), ("plan_id.sale_line_id.order_id.state", "!=", "cancel"),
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
