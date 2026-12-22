from collections import defaultdict
from datetime import datetime, time, timedelta

import pytz

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tools import format_amount, format_date, formatLang


STAGES = [
    ("substrate", "Preparación de sustrato"), ("fill", "Llenado de bandejas"),
    ("sow", "Siembra"), ("germination", "Germinación"), ("grow", "Desarrollo"),
    ("sort", "Selección y clasificación"), ("dispatch", "Despacho"),
]


def ratio(numerator, denominator):
    return numerator / denominator if numerator is not None and denominator else None


class RecipeOperation(models.Model):
    _inherit = "mrp.routing.workcenter"

    step_nursery_kpi_stage = fields.Selection(STAGES, string="Etapa del panel operacional")

    def _nursery_panel_stage(self):
        if not self:
            return False
        self.ensure_one()
        if self.step_nursery_kpi_stage:
            return self.step_nursery_kpi_stage
        name = (self.with_context(lang="en_US").name or "").strip().casefold()
        return {title.casefold(): key for key, title in STAGES}.get(name) or {
            "desarrollo y registro": "grow",
            "germinación y registro": "germination",
            "preparación de despacho": "dispatch",
            "siembra y preparación de bandejas": "sow",
        }.get(name)


class NurseryComponentConsumption(models.Model):
    _inherit = "stock.move"

    step_nursery_component_standard = fields.Float(
        string="Cantidad estándar", related="product_uom_qty", digits="Product Unit of Measure",
    )
    step_nursery_component_consumed = fields.Float(
        string="Consumido real", digits="Product Unit of Measure", compute="_compute_nursery_component_loss",
    )
    step_nursery_component_loss = fields.Float(
        string="Merma o pérdida", digits="Product Unit of Measure", compute="_compute_nursery_component_loss",
    )

    @api.depends("state", "picked", "quantity", "product_uom_qty")
    def _compute_nursery_component_loss(self):
        for move in self:
            recorded = move.state == "done" or (move.picked and move.state != "cancel")
            move.step_nursery_component_consumed = move.quantity if recorded else 0
            move.step_nursery_component_loss = move.quantity - move.product_uom_qty if recorded else 0


class SowingWorkorder(models.Model):
    _inherit = "mrp.workorder"

    step_nursery_kpi_stage = fields.Selection(STAGES, compute="_compute_nursery_kpi_stage")

    @api.depends("operation_id.step_nursery_kpi_stage", "operation_id.name")
    def _compute_nursery_kpi_stage(self):
        for workorder in self:
            workorder.step_nursery_kpi_stage = workorder.operation_id._nursery_panel_stage()
    step_nursery_seeds_used = fields.Integer(
        string="Semillas utilizadas",
        help="Total de semillas utilizadas en esta OT de siembra para las bandejas registradas.",
    )

    @api.constrains("step_nursery_seeds_used")
    def _check_step_nursery_seeds_used(self):
        if any(order.step_nursery_seeds_used < 0 for order in self):
            raise ValidationError(_("Registre un número no negativo de semillas utilizadas."))


class NurseryPanelQualityMeasurement(models.Model):
    _inherit = "step.nursery.quality.measurement"

    step_nursery_mortality_available = fields.Boolean(compute="_compute_step_nursery_mortality_available")
    step_nursery_mortality_recorded = fields.Boolean(
        string="Mortandad registrada",
        help="Marque también cuando el control confirmó cero plantas muertas.",
    )
    step_nursery_dead_plants = fields.Integer(string="Plantas muertas")

    @api.depends("measurement_uom_id.step_quality_basis", "check_id.workorder_id.step_nursery_kpi_stage",
                 "check_id.operation_id.step_nursery_kpi_stage", "check_id.operation_id.name")
    def _compute_step_nursery_mortality_available(self):
        for line in self:
            check = line.check_id
            operation = check.workorder_id.operation_id or check.operation_id
            line.step_nursery_mortality_available = (
                operation._nursery_panel_stage() == "grow" and line.measurement_uom_id.step_quality_basis == "plant"
            )

    @api.constrains("step_nursery_mortality_recorded", "step_nursery_dead_plants", "failure_qty",
                    "measurement_uom_id", "check_id")
    def _check_step_nursery_mortality(self):
        for line in self:
            if line.step_nursery_dead_plants and not line.step_nursery_mortality_recorded:
                raise ValidationError(_("Marque Mortandad registrada al ingresar la cantidad de plantas muertas."))
            if line.step_nursery_mortality_recorded and (
                not line.step_nursery_mortality_available or not 0 <= line.step_nursery_dead_plants <= line.failure_qty
            ):
                raise ValidationError(_("Registre la mortandad en plantas de Desarrollo y dentro del total de fallas."))


class NurseryOperationalPanel(models.TransientModel):
    _name = "step.nursery.operational.panel"
    _description = "Panel operacional de vivero"

    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company, readonly=True)
    period = fields.Selection([
        ("yesterday", "Ayer"), ("today", "Hoy"), ("week", "Semana"), ("month", "Mes"),
        ("quarter", "Trimestre"), ("season", "Temporada"),
    ], required=True, default="week", string="Período")
    season_id = fields.Many2one("step.temporada", string="Temporada")
    partner_id = fields.Many2one("res.partner", string="Cliente")
    production_id = fields.Many2one("mrp.production", string="Orden de fabricación")
    species_id = fields.Many2one("step.especie", string="Especie")
    greenhouse_id = fields.Many2one("stock.location", string="Invernadero")
    available_greenhouse_ids = fields.Many2many("stock.location", compute="_compute_available_greenhouses")
    filter_date_from = fields.Date(string="Desde")
    filter_date_to = fields.Date(string="Hasta")
    date_from = fields.Date(string="Desde", readonly=True)
    date_to = fields.Date(string="Hasta", readonly=True)
    panel = fields.Html(readonly=True, string="Indicadores")

    @api.onchange("period")
    def _onchange_initial_week(self):
        """Render the first week on opening the form, without persisting a transient."""
        if (self._origin or self.period != "week" or self.panel
                or not self.company_id.step_nursery_company
                or not self.env.user.has_group("step_nursery_operations.group_nursery_operator")):
            return
        self.filter_date_from, self.filter_date_to = self._filter_dates()
        try:
            self.update(self._panel_values())
        except AccessError:
            # Keep the filters available even if this broad query is restricted.
            self.panel = False

    def _period_dates(self):
        self.ensure_one()
        today = fields.Date.context_today(self)
        if self.period == "yesterday":
            return (today - timedelta(days=1),) * 2
        if self.period == "today":
            return today, today
        if self.period == "week":
            return fields.Date.start_of(today, "week"), fields.Date.end_of(today, "week")
        if self.period == "month":
            return fields.Date.start_of(today, "month"), fields.Date.end_of(today, "month")
        if self.period == "quarter":
            return fields.Date.start_of(today, "quarter"), fields.Date.end_of(today, "quarter")
        season = self.season_id
        season.check_access("read")
        if season.company_id and season.company_id != self.company_id:
            raise UserError(_("Seleccione una temporada de la compañía actual."))
        if not season.start_date or not season.end_date or season.start_date > season.end_date:
            raise UserError(_("Seleccione una temporada con fechas de inicio y término en el maestro."))
        return season.start_date, season.end_date

    def _filter_dates(self):
        first, last = self._period_dates()
        first, last = self.filter_date_from or first, self.filter_date_to or last
        if first > last:
            raise UserError(_("La fecha Desde debe ser anterior o igual a Hasta."))
        return first, last

    @api.onchange("season_id")
    def _onchange_panel_season(self):
        if self.period == "season":
            self.filter_date_from = self.season_id.start_date
            self.filter_date_to = self.season_id.end_date

    def _select_panel_period(self, period):
        self.ensure_one()
        self.period = period
        if period == "season" and not self.season_id:
            first, last = False, False
        else:
            first, last = self._period_dates()
        self.write({"filter_date_from": first, "filter_date_to": last, "panel": False})
        return self._panel_action()

    def action_select_week(self):
        return self._select_panel_period("week")

    def action_select_month(self):
        return self._select_panel_period("month")

    def action_select_season(self):
        return self._select_panel_period("season")

    def _utc_bounds(self, first, last):
        zone = pytz.timezone(self.env.context.get("tz") or self.env.user.tz or "America/Santiago")
        return tuple(
            zone.localize(datetime.combine(day, time.min)).astimezone(pytz.UTC).replace(tzinfo=None)
            for day in (first, last + timedelta(days=1))
        )

    def _plans_and_orders(self):
        domain = [("company_id", "=", self.company_id.id),
                  ("order_state", "in", ["sale", "done"])]
        if self.greenhouse_id:
            domain.append(("greenhouse_id", "=", self.greenhouse_id.id))
        if self.partner_id:
            domain.append(("partner_id.commercial_partner_id", "=",
                           self.partner_id.commercial_partner_id.id))
        if self.species_id:
            domain.append(("cycle_id.species_id", "=", self.species_id.id))
        if self.period == "season":
            domain.append(("cycle_id.season_id", "=", self.season_id.id))
        if self.production_id:
            domain.append(("production_id", "=", self.production_id.id))
        plans = self.env["step.nursery.plan"].search(domain)
        orders = plans.production_id.filtered(lambda order: order.state != "cancel")
        if not (self.greenhouse_id or self.partner_id or self.species_id or self.period == "season"):
            mo_domain = [("company_id", "=", self.company_id.id), ("state", "!=", "cancel")]
            if self.production_id:
                mo_domain.append(("id", "=", self.production_id.id))
            orders |= self.env["mrp.production"].search(mo_domain)
        return plans, orders.filtered("step_is_nursery_manufacturing")

    def _row(self, label, value=None, unit=None, *, detail=None, standard=None):
        def display(number):
            if number is None:
                return "—"
            if unit == "currency":
                return format_amount(self.env, number, self.company_id.currency_id)
            if unit == "%":
                return f"{formatLang(self.env, number * 100, digits=2)} %"
            return " ".join(part for part in (formatLang(self.env, number, digits=2), unit) if part)

        # Percentages use 0–100%. Other bars share a scale within their row.
        # Out-of-range rates and signed results stay visible as text.
        actual_width = standard_width = None
        if value is not None and value >= 0:
            if unit == "%":
                if value <= 1 and (standard is None or 0 <= standard <= 1):
                    actual_width = 100 * value
                    standard_width = 100 * standard if standard is not None else None
            elif standard is not None and standard >= 0 and max(value, standard):
                scale = max(value, standard)
                actual_width = 100 * value / scale
                standard_width = 100 * standard / scale
        return {
            "label": label, "value": display(value), "detail": detail, "standard": display(standard),
            "actual_style": f"width: {actual_width:.2f}%" if actual_width is not None else None,
            "standard_style": f"width: {standard_width:.2f}%" if standard_width is not None else None,
            "negative": value is not None and value < 0,
        }

    def _sowing_metrics(self, orders, start, stop, first, last):
        sowing = orders.workorder_ids.filtered(lambda order: order.step_nursery_kpi_stage == "sow")
        productivity = self.env["mrp.workcenter.productivity"].search([
            ("workorder_id", "in", sowing.ids), ("date_start", ">=", start), ("date_start", "<", stop),
            ("date_end", "!=", False), ("step_nursery_tray_qty", ">", 0),
        ])
        labor_trays = sum(productivity.mapped("step_nursery_tray_qty"))
        labor_hours = sum(productivity.mapped("step_nursery_hours_worked"))
        machining = "step.hrs.machinery.line"
        machines_rate = None
        if machining in self.env.registry and "step_maq_workorder_id" in self.env[machining]._fields:
            machine_rows = self.env[machining]
            if machine_rows.has_access("read"):
                machines_rate = self._sowing_machine_rate(machine_rows, productivity, first, last)
        return machines_rate, ratio(labor_trays, labor_hours / 8)

    def _sowing_machine_rate(self, model, productivity, first, last):
        rows = model.search([
            ("step_maq_workorder_id", "in", productivity.workorder_id.ids),
            ("company_id", "=", self.company_id.id),
            ("date", ">=", first), ("date", "<=", last),
            ("hrs_maquina", ">", 0),
        ])
        workorders = rows.step_maq_workorder_id
        trays = sum(productivity.filtered(lambda line: line.workorder_id in workorders).mapped("step_nursery_tray_qty"))
        return ratio(trays, sum(rows.mapped("hrs_maquina")))

    def _location_rate(self, plans, first, last, location_field):
        locations = plans.mapped(location_field).filtered(lambda loc: loc.step_nursery_tray_capacity > 0)
        slots = self.env["step.nursery.slot"].search([
            ("plan_id", "in", plans.ids), ("location_id", "in", locations.ids),
            ("start_date", "<=", last), ("end_date", ">=", first),
        ]).filtered(lambda slot: slot.plan_id[location_field] == slot.location_id)
        occupied_days = sum(slot.trays * ((min(slot.end_date, last) - max(slot.start_date, first)).days + 1)
                            for slot in slots)
        capacity = sum(locations.mapped("step_nursery_tray_capacity"))
        return ratio(occupied_days, capacity * ((last - first).days + 1))

    def _greenhouses(self):
        return self.env["step.nursery.plan"].search([
            ("company_id", "=", self.company_id.id), ("greenhouse_id", "!=", False),
        ]).greenhouse_id.filtered(lambda location: location.active and location.step_nursery_tray_capacity > 0)
    @api.depends("company_id")
    def _compute_available_greenhouses(self):
        for panel in self:
            panel.available_greenhouse_ids = panel._greenhouses()

    def _weekly_capacity(self):
        greenhouses = self.greenhouse_id or self._greenhouses()
        return sum(greenhouses.mapped("step_nursery_tray_capacity")) * 7

    def _planning(self, plans, start, stop, first, last):
        first_week = fields.Date.start_of(first, "week")
        last_week = fields.Date.start_of(last, "week")
        week_start, week_stop = self._utc_bounds(first_week, last_week + timedelta(days=6))
        committed = defaultdict(int)
        for plan in plans.filtered(lambda row: row.promised_at and week_start <= row.promised_at < week_stop):
            local_date = fields.Date.context_today(self, plan.promised_at)
            committed[fields.Date.start_of(local_date, "week")] += plan.tray_count
        capacity = self._weekly_capacity()
        weekly = []
        for offset in range(0, (last_week - first_week).days + 1, 7):
            week = first_week + timedelta(days=offset)
            label = _("Semana del %s", format_date(self.env, week))
            planned = committed[week]
            available = capacity - planned if capacity else None
            weekly.extend([
                dict(self._row(_("Producción comprometida"), planned, _("bandejas")), week=label),
                self._row(_("Producción disponible"), available, _("bandejas")),
                self._row(_("Disponibilidad"), ratio(available, capacity), "%"),
            ])
        try:
            delivery_days = self._delivery_days(plans, start, stop)
        except AccessError:
            delivery_days = []
        return weekly + [
            self._row(_("Días entre pedido y último despacho"), ratio(sum(delivery_days), len(delivery_days)), _("días")),
        ]

    def _delivery_days(self, plans, start, stop):
        delivery_days = []
        for order in plans.order_id:
            pickings = order.picking_ids.filtered(lambda picking: picking.picking_type_code == "outgoing")
            if pickings.filtered(lambda picking: picking.state not in ("done", "cancel")):
                continue
            outgoing = pickings.filtered(lambda picking: picking.state == "done" and picking.date_done)
            dispatched = max(outgoing.mapped("date_done"), default=None)
            if order.date_order and dispatched and start <= dispatched < stop:
                day = fields.Date.context_today(self, dispatched)
                ordered = fields.Date.context_today(self, order.date_order)
                delivery_days.append((day - ordered).days)
        return delivery_days

    def _costs(self, plans, orders, start, stop):
        costs = {}
        for order in orders.filtered(lambda mo: mo.state == "done" and mo.date_finished
                                     and start <= mo.date_finished < stop):
            try:
                values = order._step_nursery_cost_values()
            except (UserError, AccessError):
                continue
            trays, _plants = order._step_nursery_quality_totals()
            costs[order.id] = (sum(values[k] for k in ("material_cost", "work_cost", "overhead_cost")), trays, values["useful"])

        def per_tray(mos):
            ids = mos.ids
            if not ids or any(i not in costs or not costs[i][1] for i in ids):
                return None
            return ratio(sum(costs[i][0] for i in ids), sum(costs[i][1] for i in ids))

        completed = orders.filtered(lambda mo: mo.state == "done" and mo.date_finished
                                    and start <= mo.date_finished < stop)
        def standard_per_tray(mos):
            if not mos or any(not mo.step_nursery_standard_trays for mo in mos):
                return None
            return ratio(sum(mos.mapped("step_nursery_standard_total")), sum(mos.mapped("step_nursery_standard_trays")))

        rows = [self._row(_("Costo por bandeja"), per_tray(completed), "currency",
                          standard=standard_per_tray(completed))]
        active_plans = plans.filtered(lambda p: p.production_id in completed)
        if completed and all(order.id in costs and costs[order.id][2] for order in completed):
            useful_cost = ratio(sum(costs[order.id][0] for order in completed), sum(costs[order.id][2] for order in completed))
        else:
            useful_cost = None
        promised_units = sum(active_plans.mapped("promised_units"))
        rows.append(self._row(_("Costo por planta útil"), useful_cost, "currency",
                              standard=ratio(sum(completed.mapped("step_nursery_standard_total")), promised_units)))
        for greenhouse in active_plans.greenhouse_id:
            matching = active_plans.filtered(lambda plan: plan.greenhouse_id == greenhouse).production_id
            unique = matching.filtered(lambda mo: mo.step_nursery_plan_ids.greenhouse_id == greenhouse)
            area = greenhouse.step_nursery_area_m2
            current = ratio(sum(costs[order.id][0] for order in unique), area) if area and unique == matching and all(order.id in costs for order in unique) else None
            budget = ratio(sum(unique.mapped("step_nursery_standard_total")), area) if area and unique == matching else None
            rows.append(self._row(_("Costo por m² · %s", greenhouse.display_name), current, "currency", standard=budget))
        for label, records, field in (
            (_("Costo por especie"), active_plans.cycle_id.species_id, "cycle_id.species_id"),
            (_("Costo por cliente"), active_plans.partner_id.commercial_partner_id, "partner_id.commercial_partner_id"),
        ):
            if not records:
                rows.append(self._row(label))
            for record in records:
                matching = active_plans.filtered(lambda plan: plan.mapped(field) == record).production_id
                unique = matching.filtered(lambda mo: mo.step_nursery_plan_ids.mapped(field) == record)
                rows.append(self._row(f"{label} · {record.display_name}",
                                      per_tray(unique) if unique == matching else None, "currency",
                                      standard=standard_per_tray(unique) if unique == matching else None))
        greenhouse_orders = orders.workorder_ids.filtered(
            lambda work: work.state == "done" and work.date_finished and start <= work.date_finished < stop
            and work.step_nursery_kpi_stage == "grow"
        )
        if not greenhouse_orders:
            rows.append(self._row(_("Costo por invernadero")))
        for center, workorders in greenhouse_orders.grouped("workcenter_id").items():
            rows.append(self._row(_("Costo por invernadero · %s", center.display_name),
                                  sum(work._cal_cost() for work in workorders), "currency",
                                  standard=sum(workorders.mapped("step_nursery_standard_stage_total"))))
        for sale in active_plans.order_id:
            sale_plans = self.env["step.nursery.plan"].search([("sale_line_id.order_id", "=", sale.id),
                                                               ("company_id", "=", self.company_id.id)])
            ids = sale_plans.production_id.ids
            margin = sales = standard_margin = None
            if (sale_plans <= active_plans and ids and all(plan.production_id for plan in sale_plans)
                    and all(mo.step_nursery_plan_ids.order_id == sale for mo in sale_plans.production_id)):
                sales = sale.currency_id._convert(sale.amount_untaxed, self.company_id.currency_id,
                                                  self.company_id, sale.date_order)
                if all(i in costs for i in ids):
                    margin = sales - sum(costs[i][0] for i in ids)
                if all(mo.step_nursery_standard_trays for mo in sale_plans.production_id):
                    standard_margin = sales - sum(sale_plans.production_id.mapped("step_nursery_standard_total"))
            rows.extend([
                self._row(_("Margen de %s", sale.display_name), margin, "currency", standard=standard_margin),
                self._row(_("Margen de %s (%)", sale.display_name), ratio(margin, sales), "%",
                          standard=ratio(standard_margin, sales)),
            ])
        if not active_plans.order_id:
            rows.extend([self._row(_("Margen por orden de venta")), self._row(_("Margen por orden de venta (%)"))])
        return rows

    def _cost_rows(self, plans, orders, start, stop):
        if not self.env.user.has_group("account.group_account_user"):
            return [self._row(_("Costos"), detail=_("Disponible para el perfil de Contabilidad."))]
        try:
            return self._costs(plans, orders, start, stop)
        except AccessError:
            return [self._row(_("Costos"), detail=_("Los documentos de origen requieren acceso de lectura."))]

    def _return_rates(self, plans, start, stop):
        plan_by_line = {plan.sale_line_id.id: plan for plan in plans if plan.sale_line_id and plan.cycle_id.cells_per_tray}
        transfers = self.env["stock.move"].search([
            ("company_id", "=", self.company_id.id), ("state", "=", "done"),
            ("date", ">=", start), ("date", "<", stop),
            "|", ("sale_line_id", "in", list(plan_by_line)),
            ("origin_returned_move_id.sale_line_id", "in", list(plan_by_line)),
        ])
        customers = defaultdict(lambda: [0, set()])
        unit = self.env.ref("uom.product_uom_unit")
        for move in transfers:
            returned = (move.location_id.usage == "customer" and move.location_dest_id.usage != "customer"
                        and move.origin_returned_move_id.location_dest_id.usage == "customer")
            delivered = move.location_dest_id.usage == "customer" and move.location_id.usage != "customer"
            if not (returned or delivered):
                continue
            sale_line = (move.origin_returned_move_id.sale_line_id or move.sale_line_id) if returned else move.sale_line_id
            plan = plan_by_line.get(sale_line.id)
            if not plan or move.product_id != plan.product_id or move.product_uom.category_id != unit.category_id:
                continue
            customer = plan.partner_id.commercial_partner_id
            customers[customer][1].add(plan.id)
            if returned:
                qty = move.product_uom._compute_quantity(move.quantity, unit, round=False)
                customers[customer][0] += qty if plan.cycle_id.quantity_basis == "trays" else qty / plan.cycle_id.cells_per_tray
        by_id = {p.id: p for p in plan_by_line.values()}
        return {
            customer: ratio(returned, sum(by_id[pid].promised_units / by_id[pid].cycle_id.cells_per_tray
                                          for pid in plan_ids))
            for customer, (returned, plan_ids) in customers.items()
        }

    def _material_consumption(self, orders, start, stop):
        """Use completed native component movements in their product's reference unit."""
        totals = defaultdict(lambda: [0.0, 0.0])
        moves = orders.move_raw_ids.filtered(
            lambda move: move.state == "done" and move.date and start <= move.date < stop
        )
        for move in moves:
            product = move.product_id
            actual = move.product_uom._compute_quantity(move.step_nursery_component_consumed, product.uom_id, round=False)
            standard = move.product_uom._compute_quantity(move.step_nursery_component_standard, product.uom_id, round=False)
            totals[product][0] += actual
            totals[product][1] += standard
        return totals

    def _material_rows(self, orders, start, stop):
        rows = []
        for product, (actual, standard) in sorted(
            self._material_consumption(orders, start, stop).items(), key=lambda item: item[0].display_name
        ):
            deviation = actual - standard
            detail = _("Desviación: %s %s", formatLang(self.env, deviation, digits=2), product.uom_id.name)
            rows.append(self._row(product.display_name, actual, product.uom_id.name,
                                  standard=standard, detail=detail))
        return rows or [self._row(_("Sin consumos de materia prima registrados en el período"))]

    @api.model
    def get_home_overview(self):
        if not self.env.user.has_group("step_nursery_operations.group_nursery_operator"):
            raise AccessError(_("Se requiere acceso a Operación de vivero."))
        data = self.env["step.nursery.plan"].get_nursery_overview()
        data.update(materials_consumed=None, materials_over_standard=None)
        if not self.env.company.step_nursery_company:
            return data
        panel = self.with_context(allowed_company_ids=self.env.company.ids).new({"period": "week"})
        first, last = panel._period_dates()
        start, stop = panel._utc_bounds(first, last)
        try:
            _plans, orders = panel._plans_and_orders()
            totals = panel._material_consumption(orders, start, stop)
        except AccessError:
            return data
        data.update(
            materials_consumed=sum(actual > 0 for actual, standard in totals.values()),
            materials_over_standard=sum(actual - standard > 0.000001
                                        for actual, standard in totals.values()),
        )
        return data

    def _component_losses(self, orders, start, stop):
        results = defaultdict(lambda: defaultdict(lambda: [0, 0]))
        moves = orders.move_raw_ids.filtered(
            lambda move: move.state == "done" and move.date and start <= move.date < stop
        )
        for move in moves:
            operation = move.workorder_id.operation_id or move.operation_id
            stage = operation._nursery_panel_stage()
            if stage not in ("substrate", "fill"):
                continue
            item = move.product_id
            actual = move.product_uom._compute_quantity(move.step_nursery_component_consumed, item.uom_id, round=False)
            planned = move.product_uom._compute_quantity(move.product_uom_qty, item.uom_id, round=False)
            results[stage][item][0] += actual - planned
            results[stage][item][1] += actual
        return results

    def _quality(self, plans, orders, start, stop):
        rows = []
        grouped = defaultdict(lambda: [0, 0])
        events = self.env["step.nursery.event"].search([
            ("company_id", "=", self.company_id.id), ("production_id", "in", orders.ids),
            ("kind", "=", "germination"), ("performed_at", ">=", start), ("performed_at", "<", stop),
        ], order="performed_at desc, id desc")
        visited = set()
        for event in events:
            order = event.production_id
            if order.id in visited:
                continue
            _trays, plants = order._step_nursery_quality_totals()
            seeds = order.move_raw_ids.move_line_ids.lot_id.filtered("step_nursery_seed")
            if len(seeds) == 1 and plants and event.sample_count == plants:
                visited.add(order.id)
                counts = grouped[seeds]
                counts[0] += event.germinated_count
                counts[1] += event.sample_count
        for lot, counts in sorted(grouped.items(), key=lambda item: (item[0].display_name, item[0].id)):
            rows.append(self._row(_("Germinación · %s", lot.display_name), ratio(*counts), "%"))
        if not rows:
            rows.append(self._row(_("Germinación por lote de semilla"),
                                  detail=_("Requiere un conteo completo y un lote de semilla identificado.")))
        losses, mortality = self._losses_by_stage(orders, start, stop)
        if not mortality:
            rows.append(self._row(_("Mortandad por invernadero")))
        for location, counts in sorted(mortality.items(), key=lambda item: item[0].display_name):
            rows.append(self._row(_("Mortandad · %s", location.display_name), ratio(*counts), "%"))
        returns = self._return_rates(plans, start, stop)
        if not returns:
            rows.append(self._row(_("Rechazo por cliente")))
        for customer, value in sorted(returns.items(), key=lambda item: item[0].display_name):
            rows.append(self._row(_("Rechazo · %s", customer.display_name), value, "%"))
        component_losses = self._component_losses(orders, start, stop)
        losses["sow"] = self._sowing_losses(orders, start, stop)
        for key, title in STAGES:
            if component_losses[key]:
                for item, counts in sorted(component_losses[key].items(), key=lambda pair: pair[0].display_name):
                    rows.append(self._row(_("Pérdidas · %(stage)s · %(product)s", stage=title,
                                            product=item.display_name), ratio(*counts), "%"))
            else:
                rows.append(self._row(_("Pérdidas · %s", title), ratio(*losses[key]), "%"))
        return rows

    def _sowing_losses(self, orders, start, stop):
        sowing = orders.workorder_ids.filtered(
            lambda order: order.step_nursery_kpi_stage == "sow"
            and order._nursery_total_seeds_used() > 0
        )
        losses = actual_cells = 0
        for order in sowing:
            trays = order.time_ids.filtered(lambda line: line.step_nursery_tray_qty > 0 and line.date_end)
            last_recorded = max(trays.mapped("date_end"), default=None)
            if not last_recorded or not start <= last_recorded < stop:
                continue
            if any(not line.step_nursery_tray_product_id.step_nursery_tray_cells for line in trays):
                continue
            cells = sum(line.step_nursery_tray_qty * line.step_nursery_tray_product_id.step_nursery_tray_cells
                        for line in trays)
            losses += order._nursery_total_seeds_used() - cells
            actual_cells += cells
        return losses, actual_cells

    def _losses_by_stage(self, orders, start, stop):
        result = defaultdict(lambda: [0, 0])
        measurements = self.env["step.nursery.quality.measurement"]
        mortality = defaultdict(lambda: [0, 0])
        if not measurements.has_access("read"):
            return result, mortality
        measurements = measurements.search([
            ("company_id", "=", self.company_id.id), ("production_id", "in", orders.ids),
            ("check_id.quality_state", "in", ("pass", "fail")),
            ("check_id.control_date", ">=", start), ("check_id.control_date", "<", stop),
        ], order="id desc")
        seen = set()
        mortality_seen = set()
        for line in measurements:
            check = line.check_id
            stage = (check.workorder_id.operation_id or check.operation_id)._nursery_panel_stage()
            basis = {"germination": "plant", "grow": "plant", "sort": "plant", "dispatch": "tray"}.get(stage)
            if not basis or check.step_nursery_quality_product_mismatch or line.measurement_uom_id.step_quality_basis != basis:
                continue
            sample, total = (line.sample_trays, line.total_trays) if basis == "tray" else (
                line.sample_plants, line.total_plants
            )
            identifier = (stage, line.production_id.id)
            if not total or sample != total:
                continue
            if stage == "grow" and line.step_nursery_mortality_recorded and identifier not in mortality_seen:
                greenhouse = line.production_id.step_nursery_plan_ids.greenhouse_id
                if len(greenhouse) == 1:
                    mortality_seen.add(identifier)
                    mortality[greenhouse][0] += line.step_nursery_dead_plants
                    mortality[greenhouse][1] += total
            if identifier not in seen:
                seen.add(identifier)
                result[stage][0] += line.failure_qty
                result[stage][1] += total
        return result, mortality

    def _panel_values(self):
        self.ensure_one()
        if self.company_id != self.env.company or not self.company_id.step_nursery_company:
            raise AccessError(_("Seleccione una empresa de vivero autorizada para consultar el panel."))
        self = self.with_context(allowed_company_ids=self.company_id.ids)
        if self.greenhouse_id and self.greenhouse_id not in self._greenhouses():
            raise UserError(_("Seleccione un invernadero de los planes de la compañía actual."))
        first, last = self._filter_dates()
        start, stop = self._utc_bounds(first, last)
        plans, orders = self._plans_and_orders()
        tray_hours, tray_operators = self._sowing_metrics(orders, start, stop, first, last)
        sections = [
            (_("Producción"), [
                self._row(_("Bandejas sembradas por hora máquina"), tray_hours),
                self._row(_("Bandejas sembradas por jornada de operario"), tray_operators),
                self._row(_("Ocupación de invernaderos"),
                          self._location_rate(plans, first, last, "greenhouse_id"), "%",
                          detail=_("Bandejas registradas en Ocupación respecto de la capacidad por día.")),
                self._row(_("Utilización de cámara de germinación"),
                          self._location_rate(plans, first, last, "chamber_id"), "%"),
            ], True, "leaf"),
            (_("Planificación"), self._planning(plans, start, stop, first, last), False, "calendar"),
            (_("Consumo de materia prima"), self._material_rows(orders, start, stop), True, "cubes"),
            (_("Costos"), self._cost_rows(plans, orders, start, stop), True, "calculator"),
            (_("Calidad"), self._quality(plans, orders, start, stop), True, "check-square-o"),
        ]
        report = self.env["ir.qweb"]._render(
            "step_nursery_operations.nursery_operational_panel_tables",
            {
                "sections": sections,
                "dates": (format_date(self.env, first), format_date(self.env, last)),
                "filters": [item.display_name for item in (
                    self.season_id if self.period == "season" else False,
                    self.greenhouse_id, self.species_id, self.partner_id, self.production_id,
                ) if item],
            },
        )
        return {"date_from": first, "date_to": last, "panel": report}

    def action_refresh(self):
        self.write(self._panel_values())
        return self._panel_action()

    def _panel_action(self):
        return {"type": "ir.actions.act_window", "res_model": self._name, "res_id": self.id,
                "view_mode": "form", "target": "current", "name": _("Panel operacional de vivero")}
