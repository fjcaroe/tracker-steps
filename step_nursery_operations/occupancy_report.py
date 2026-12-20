from collections import defaultdict
from datetime import datetime, time, timedelta

import pytz

from odoo import _, api, Command, fields, models
from odoo.exceptions import AccessError, UserError


_OCCUPANCY_BUILD = object()
CAPACITY_STAGES = [("germination", "Germinación"), ("grow", "Desarrollo")]


class NurseryOccupancy(models.TransientModel):
    _name = "step.nursery.occupancy"
    _description = "Consulta de ocupación de vivero"

    company_id = fields.Many2one("res.company", default=lambda self: self.env.company, required=True, readonly=True)
    period = fields.Selection([("week", "Semana"), ("month", "Mes")], default="week", required=True)
    date_from = fields.Date(string="Desde", default=lambda self: fields.Date.context_today(self), required=True)
    date_to = fields.Date(string="Hasta", default=lambda self: fields.Date.context_today(self), required=True)
    location_id = fields.Many2one("stock.location", string="Nave o mesón")
    available_bench_ids = fields.Many2many("stock.location", compute="_compute_available_benches")
    bench_id = fields.Many2one("stock.location", string="Ubicación",
                               help="Ubicación definida en la hoja Ubicaciones de la nave seleccionada.")
    partner_id = fields.Many2one("res.partner", string="Cliente")
    species_id = fields.Many2one("step.especie", string="Especie")
    season_id = fields.Many2one(
        "step.temporada", string="Temporada del mix", required=True,
        help="Temporada de los ciclos para la capacidad máxima. Las bandejas reales y planificadas se consultan por las fechas del informe.",
        default=lambda self: self.env["step.nursery.cycle"].search(
            [("company_id", "=", self.env.company.id)], order="season_id desc, id desc", limit=1
        ).season_id,
    )
    mix_mode = fields.Selection(
        [("equal", "Distribución equivalente"), ("custom", "Distribución personalizada")],
        string="Mix de capacidad", default="equal", required=True,
    )
    mix_line_ids = fields.One2many("step.nursery.occupancy.mix", "wizard_id", string="Distribución")
    line_ids = fields.One2many("step.nursery.occupancy.line", "wizard_id", readonly=True)

    @api.depends("location_id.child_ids", "location_id.child_ids.active",
                 "location_id.child_ids.usage", "location_id.child_ids.company_id")
    def _compute_available_benches(self):
        for wizard in self:
            wizard.available_bench_ids = wizard.location_id._nursery_sector_children()

    @api.onchange("location_id")
    def _onchange_location_bench(self):
        if self.bench_id not in self.available_bench_ids:
            self.bench_id = False

    def _mix_options(self):
        """Each germination species has equal tray-format shares within its share."""
        self.ensure_one()
        cycles = self.env["step.nursery.cycle"].search([
            ("company_id", "=", self.company_id.id), ("season_id", "=", self.season_id.id),
        ])
        rates = defaultdict(list)
        for cycle in cycles:
            if cycle.chamber_days > 0:
                rates[("germination", cycle.species_id.id, False)].append(1 / cycle.chamber_days)
            if cycle.growing_days > 0:
                rates[("grow", cycle.species_id.id, cycle.tray_id.id)].append(1 / cycle.growing_days)
        return {key: sum(values) / len(values) for key, values in rates.items()}

    @api.onchange("season_id", "mix_mode")
    def _onchange_mix(self):
        if self.mix_mode != "custom":
            self.mix_line_ids = [Command.clear()]
            return
        options = self._mix_options()
        counts = {stage: sum(key[0] == stage for key in options) for stage, _ in CAPACITY_STAGES}
        self.mix_line_ids = [Command.clear()] + [
            Command.create({"stage": stage, "species_id": species, "tray_id": tray,
                            "percentage": 100 / counts[stage]})
            for stage, species, tray in options
        ]

    def _capacity_rates(self):
        options = self._mix_options()
        if self.mix_mode == "custom":
            weights = {}
            for line in self.mix_line_ids:
                key = (line.stage, line.species_id.id, line.tray_id.id)
                if key in weights or key not in options or not 0 <= line.percentage <= 100:
                    raise UserError(_("Revise las especies, bandejas y porcentajes del mix de la temporada."))
                weights[key] = line.percentage / 100
            for stage in {key[0] for key in options}:
                if abs(sum(value for key, value in weights.items() if key[0] == stage) - 1) > 0.000001:
                    raise UserError(_("La distribución de cada etapa debe sumar 100 %."))
        else:
            weights = {key: 1 / sum(other[0] == key[0] for other in options) for key in options}
        return {key: rate * weights.get(key, 0) for key, rate in options.items()}

    def _location_stages(self, locations):
        plans = self.env["step.nursery.plan"].search([
            ("company_id", "=", self.company_id.id), "|",
            ("chamber_id", "in", locations.ids), ("greenhouse_id", "in", locations.ids),
        ])
        stages = defaultdict(set)
        for plan in plans:
            stages[plan.chamber_id.id].add("germination")
            stages[plan.greenhouse_id.id].add("grow")
        for slot in self.env["step.nursery.slot"].search([("location_id", "in", locations.ids)]):
            stage = slot.operation_id._nursery_panel_stage()
            if stage in dict(CAPACITY_STAGES):
                stages[slot.location_id.id].add(stage)
        result = {}
        for location in locations:
            native = stages[location.id]
            name = location.name.casefold().strip()
            if location.step_nursery_capacity_stage:
                result[location.id] = location.step_nursery_capacity_stage
            elif len(native) == 1:
                result[location.id] = next(iter(native))
            elif not native and name.startswith(("cámara de germinación", "camara de germinacion")):
                result[location.id] = "germination"
            elif not native and name.startswith("invernadero"):
                result[location.id] = "grow"
            else:
                result[location.id] = False
        return result

    def _dates(self):
        self.ensure_one()
        if self.date_from > self.date_to:
            raise UserError(_("La fecha Desde debe ser anterior o igual a Hasta."))
        first = fields.Date.start_of(self.date_from, self.period)
        last = fields.Date.end_of(self.date_to, self.period)
        zone = pytz.timezone(self.env.context.get("tz") or self.env.user.tz or "America/Santiago")
        start, stop = (
            zone.localize(datetime.combine(day, time.min)).astimezone(pytz.UTC).replace(tzinfo=None)
            for day in (first, last + timedelta(days=1))
        )
        step = {"weeks": 1} if self.period == "week" else {"months": 1}
        periods = []
        while first <= last:
            periods.append(first)
            first = fields.Date.add(first, **step)
        return periods, start, stop

    def _location_for_workorder(self, workorder, plans, local_date):
        slots = plans.slot_ids.filtered(lambda slot: slot.operation_id == workorder.operation_id
                                        and slot.operation_id and slot.start_date <= local_date <= slot.end_date)
        if slots:
            locations = slots.location_id
            benches = slots.bench_id
            bench_id = benches.id if len(locations) == 1 and len(benches) == 1 and all(slot.bench_id for slot in slots) else False
            return True, locations.id if len(locations) == 1 else False, bench_id
        fields_by_stage = {"germination": "chamber_id", "grow": "greenhouse_id"}
        location_field = fields_by_stage.get(workorder.step_nursery_kpi_stage)
        if not location_field:
            return False, False, False
        locations = plans.mapped(location_field)
        complete = all(plan[location_field] for plan in plans)
        benches = plans.bench_id
        bench_id = benches.id if (location_field == "greenhouse_id" and complete and len(locations) == 1
                                 and len(benches) == 1 and all(plan.bench_id for plan in plans)) else False
        return True, locations.id if complete and len(locations) == 1 else False, bench_id

    def _recorded_trays(self, start, stop, location_stages):
        work_logs = self.env["mrp.workcenter.productivity"].search([
            ("company_id", "=", self.company_id.id), ("date_end", ">=", start), ("date_end", "<", stop),
            ("step_nursery_tray_qty", ">", 0), ("workorder_id.state", "!=", "cancel"),
            ("workorder_id.production_id.state", "!=", "cancel"),
        ])
        rows = defaultdict(float)
        for log in work_logs:
            workorder = log.workorder_id
            plans = workorder.production_id.step_nursery_plan_ids.filtered(lambda plan: plan.order_state == "sale")
            if not plans:
                continue
            local_date = fields.Date.context_today(self, log.date_end)
            occupancy, location_id, bench_id = self._location_for_workorder(workorder, plans, local_date)
            if not occupancy or (self.location_id and self.location_id.id != location_id):
                continue
            if self.bench_id and self.bench_id.id != bench_id:
                continue
            partners, species = plans.partner_id, plans.cycle_id.species_id
            partner_id = partners.id if len(partners) == 1 else False
            species_id = species.id if len(species) == 1 else False
            if (self.partner_id and self.partner_id.id != partner_id) or (self.species_id and self.species_id.id != species_id):
                continue
            period = fields.Date.start_of(local_date, self.period)
            stage = location_stages.get(location_id) or workorder.step_nursery_kpi_stage
            stage = stage if stage in dict(CAPACITY_STAGES) else False
            trays = plans.cycle_id.tray_id
            tray_id = trays.id if stage == "grow" and len(trays) == 1 else False
            rows[(period, location_id, partner_id, species_id, stage, tray_id, bench_id)] += log.step_nursery_tray_qty
        return rows

    def _planned_trays(self, periods, location_stages):
        intervals = [(period, fields.Date.end_of(period, self.period)) for period in periods]
        domain = [
            ("company_id", "=", self.company_id.id), ("plan_id.order_state", "=", "sale"),
            ("plan_id.production_id", "!=", False), ("plan_id.production_id.state", "!=", "cancel"),
            ("start_date", "<=", intervals[-1][1]), ("end_date", ">=", intervals[0][0]),
        ]
        if self.location_id:
            domain.append(("location_id", "=", self.location_id.id))
        if self.bench_id:
            domain.append(("bench_id", "=", self.bench_id.id))
        if self.partner_id:
            domain.append(("plan_id.partner_id", "=", self.partner_id.id))
        if self.species_id:
            domain.append(("plan_id.cycle_id.species_id", "=", self.species_id.id))
        rows = defaultdict(float)
        for slot in self.env["step.nursery.slot"].search(domain):
            plan = slot.plan_id
            stage = location_stages.get(slot.location_id.id)
            if not stage:
                operation_stage = slot.operation_id._nursery_panel_stage()
                stage = operation_stage if operation_stage in dict(CAPACITY_STAGES) else False
            tray_id = plan.cycle_id.tray_id.id if stage == "grow" else False
            duration = (slot.end_date - slot.start_date).days + 1
            for period, period_end in intervals:
                first = max(slot.start_date, period)
                last = min(slot.end_date, period_end)
                if first <= last:
                    key = (period, slot.location_id.id, plan.partner_id.id,
                           plan.cycle_id.species_id.id, stage, tray_id, slot.bench_id.id)
                    rows[key] += slot.trays * ((last - first).days + 1) / duration
        return rows

    def _build_lines(self):
        self.ensure_one()
        self.check_access("write")
        if self.company_id != self.env.company or not self.company_id.step_nursery_company:
            raise AccessError(_("Seleccione una empresa de vivero autorizada."))
        locations = self.env["stock.location"].search([
            ("company_id", "=", self.company_id.id), ("usage", "=", "internal"),
            ("step_nursery_tray_capacity", ">", 0),
        ]).filtered(lambda location: not location.location_id.step_nursery_tray_capacity)
        if self.location_id:
            if self.location_id not in locations:
                raise UserError(_("Seleccione una nave o mesón con capacidad de la compañía actual."))
            locations = self.location_id
        if self.bench_id and self.bench_id not in self.available_bench_ids:
            raise UserError(_("Seleccione una ubicación de la nave actual en su hoja Ubicaciones."))
        self = self.with_context(allowed_company_ids=self.company_id.ids)
        periods, start, stop = self._dates()
        location_stages = self._location_stages(locations)
        rates = self._capacity_rates()
        actuals = self._recorded_trays(start, stop, location_stages)
        planned = self._planned_trays(periods, location_stages)
        days = 7 if self.period == "week" else 30
        capacities = {}
        for location in locations:
            stage = location_stages[location.id]
            for (mix_stage, species_id, tray_id), rate in rates.items():
                if stage == mix_stage and (not self.species_id or self.species_id.id == species_id):
                    capacities[(location.id, stage, species_id, tray_id)] = (
                        (self.bench_id or location).step_nursery_tray_capacity * days * rate
                    )
        totals = defaultdict(float)
        planned_totals = defaultdict(float)
        capacity_totals = defaultdict(float)
        details = []
        for key in actuals.keys() | planned.keys():
            period, location_id, partner_id, species_id, stage, tray_id, bench_id = key
            actual_qty = actuals.get(key, 0)
            planned_qty = planned.get(key, 0)
            totals[(period, location_id)] += actual_qty
            planned_totals[(period, location_id)] += planned_qty
            details.append({
                "wizard_id": self.id, "line_kind": "detail", "period_date": period, "location_id": location_id,
                "partner_id": partner_id, "species_id": species_id, "stage": stage, "tray_id": tray_id, "bench_id": bench_id,
                "tray_qty": actual_qty, "planned_tray_qty": planned_qty,
                "capacity_qty": capacities.get((location_id, stage, species_id, tray_id), 0),
            })
        for period in periods:
            for (location_id, stage, species_id, tray_id), capacity in capacities.items():
                capacity_totals[(period, location_id)] += capacity
                details.append({
                    "wizard_id": self.id, "line_kind": "baseline", "period_date": period,
                    "location_id": location_id, "stage": stage, "species_id": species_id,
                    "tray_id": tray_id, "capacity_qty": capacity, "bench_id": self.bench_id.id,
                })
            # Include locations with no cycles or unresolved stage so their actuals remain visible.
            for location in locations:
                capacity_totals.setdefault((period, location.id), 0)
        summary = [{
            "wizard_id": self.id, "line_kind": "summary", "period_date": period,
            "location_id": location_id, "stage": location_stages.get(location_id),
            "bench_id": self.bench_id.id,
            "tray_qty": totals.get((period, location_id), 0),
            "planned_tray_qty": planned_totals.get((period, location_id), 0),
            "capacity_qty": capacity_totals.get((period, location_id), 0),
        } for period, location_id in totals.keys() | planned_totals.keys() | capacity_totals.keys()]
        for row in summary:
            if not any(detail["period_date"] == row["period_date"] and detail["location_id"] == row["location_id"]
                       for detail in details):
                details.append({**row, "line_kind": "baseline"})
        self.line_ids.unlink()
        self.env["step.nursery.occupancy.line"].with_context(nursery_occupancy_build=_OCCUPANCY_BUILD).create(summary + details)

    def action_open(self):
        self._build_lines()
        comparative = self.env.context.get("nursery_comparative")
        list_view = self.env.ref("step_nursery_operations.view_nursery_occupancy_line_list")
        pivot_view = self.env.ref("step_nursery_operations.view_nursery_occupancy_line_pivot")
        search = self.env.ref("step_nursery_operations.view_nursery_occupancy_line_search")
        return {
            "type": "ir.actions.act_window", "res_model": "step.nursery.occupancy.line",
            "name": _("Informe de ocupación comparativa") if comparative else _("Informe de ocupación"),
            "views": [(pivot_view.id, "pivot"), (list_view.id, "list")] if comparative else [(list_view.id, "list")],
            "search_view_id": search.id,
            "domain": [("wizard_id", "=", self.id), ("line_kind", "!=" if comparative else "=", "summary")],
        }


class NurseryOccupancyMix(models.TransientModel):
    _name = "step.nursery.occupancy.mix"
    _description = "Distribución de capacidad de vivero"
    _order = "stage, species_id, tray_id"

    wizard_id = fields.Many2one("step.nursery.occupancy", required=True, ondelete="cascade")
    stage = fields.Selection(CAPACITY_STAGES, string="Etapa", required=True)
    species_id = fields.Many2one("step.especie", string="Especie", required=True)
    tray_id = fields.Many2one("product.product", string="Formato de bandeja")
    percentage = fields.Float(string="Capacidad física (%)", digits=(16, 6), required=True)


class NurseryOccupancyLine(models.TransientModel):
    _name = "step.nursery.occupancy.line"
    _description = "Ocupación de vivero por período y ubicación"
    _rec_name = "location_id"
    _order = "period_date, location_id, partner_id, species_id"

    wizard_id = fields.Many2one("step.nursery.occupancy", required=True, ondelete="cascade", index=True)
    line_kind = fields.Selection([("summary", "Resumen"), ("detail", "Registro"), ("baseline", "Capacidad")], required=True)
    period_date = fields.Date(string="Fecha de ocupación", required=True)
    location_id = fields.Many2one("stock.location", string="Nave o mesón")
    bench_id = fields.Many2one("stock.location", string="Ubicación")
    partner_id = fields.Many2one("res.partner", string="Cliente")
    species_id = fields.Many2one("step.especie", string="Especie")
    tray_qty = fields.Float(string="Bandejas reales", digits="Product Unit of Measure")
    stage = fields.Selection(CAPACITY_STAGES, string="Etapa")
    tray_id = fields.Many2one("product.product", string="Formato de bandeja")
    planned_tray_qty = fields.Float(
        string="Bandejas planificadas",
        digits=(16, 6),
        help="Bandejas de la MO distribuidas proporcionalmente según los días de ocupación del lote en cada período.",
    )
    capacity_qty = fields.Float(string="Bandejas máximas", digits=(16, 6),
                                help="Capacidad compartida de la nave. Al consultar una ubicación en particular, corresponde a la capacidad configurada en ella.")

    @api.model_create_multi
    def create(self, values):
        if self.env.context.get("nursery_occupancy_build") is not _OCCUPANCY_BUILD:
            raise AccessError(_("Genere el informe desde el asistente de ocupación."))
        return super().create(values)

    @api.model
    def _read_group(self, domain, groupby=(), aggregates=(), having=(), offset=0, limit=None, order=None):
        groupby = tuple(groupby)
        aggregates = tuple(aggregates)
        groups = super()._read_group(domain, groupby, aggregates, having, offset, limit, order)
        if "capacity_qty:sum" not in aggregates:
            return groups
        # Capacity belongs to a location and period, even when several customers use it.
        capacity_groups = tuple(dict.fromkeys((*groupby, "wizard_id", "location_id", "period_date:day",
                                              "stage", "species_id", "tray_id")))
        totals = defaultdict(float)
        for row in super()._read_group(domain, capacity_groups, ("capacity_qty:max",)):
            totals[row[:len(groupby)]] += row[-1] or 0
        position = len(groupby) + aggregates.index("capacity_qty:sum")
        return [row[:position] + (totals[row[:len(groupby)]],) + row[position + 1:] for row in groups]
