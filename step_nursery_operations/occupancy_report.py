from collections import defaultdict
from datetime import datetime, time, timedelta

import pytz

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError


_OCCUPANCY_BUILD = object()


class NurseryOccupancy(models.TransientModel):
    _name = "step.nursery.occupancy"
    _description = "Consulta de ocupación de vivero"

    company_id = fields.Many2one("res.company", default=lambda self: self.env.company, required=True, readonly=True)
    period = fields.Selection([("week", "Semana"), ("month", "Mes")], default="week", required=True)
    date_from = fields.Date(string="Desde", default=lambda self: fields.Date.context_today(self), required=True)
    date_to = fields.Date(string="Hasta", default=lambda self: fields.Date.context_today(self), required=True)
    location_id = fields.Many2one("stock.location", string="Nave o mesón")
    partner_id = fields.Many2one("res.partner", string="Cliente")
    species_id = fields.Many2one("step.especie", string="Especie")
    line_ids = fields.One2many("step.nursery.occupancy.line", "wizard_id", readonly=True)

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
            return True, locations.id if len(locations) == 1 else False
        fields_by_stage = {"germination": "chamber_id", "grow": "greenhouse_id"}
        location_field = fields_by_stage.get(workorder.step_nursery_kpi_stage)
        if not location_field:
            return False, False
        locations = plans.mapped(location_field)
        complete = all(plan[location_field] for plan in plans)
        return True, locations.id if complete and len(locations) == 1 else False

    def _recorded_trays(self, start, stop):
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
            occupancy, location_id = self._location_for_workorder(workorder, plans, local_date)
            if not occupancy or (self.location_id and self.location_id.id != location_id):
                continue
            partners, species = plans.partner_id, plans.cycle_id.species_id
            partner_id = partners.id if len(partners) == 1 else False
            species_id = species.id if len(species) == 1 else False
            if (self.partner_id and self.partner_id.id != partner_id) or (self.species_id and self.species_id.id != species_id):
                continue
            period = fields.Date.start_of(local_date, self.period)
            rows[(period, location_id, partner_id, species_id)] += log.step_nursery_tray_qty
        return rows

    def _planned_trays(self, periods):
        intervals = [(period, fields.Date.end_of(period, self.period)) for period in periods]
        domain = [
            ("company_id", "=", self.company_id.id), ("plan_id.order_state", "=", "sale"),
            ("plan_id.production_id", "!=", False), ("plan_id.production_id.state", "!=", "cancel"),
            ("start_date", "<=", intervals[-1][1]), ("end_date", ">=", intervals[0][0]),
        ]
        if self.location_id:
            domain.append(("location_id", "=", self.location_id.id))
        if self.partner_id:
            domain.append(("plan_id.partner_id", "=", self.partner_id.id))
        if self.species_id:
            domain.append(("plan_id.cycle_id.species_id", "=", self.species_id.id))
        rows = defaultdict(int)
        for slot in self.env["step.nursery.slot"].search(domain):
            plan = slot.plan_id
            for period, period_end in intervals:
                first = max(slot.start_date, period)
                last = min(slot.end_date, period_end)
                if first <= last:
                    key = (period, slot.location_id.id, plan.partner_id.id, plan.cycle_id.species_id.id)
                    rows[key] += slot.trays * ((last - first).days + 1)
        return rows

    def _build_lines(self):
        self.ensure_one()
        self.check_access("write")
        if self.company_id != self.env.company or not self.company_id.step_nursery_company:
            raise AccessError(_("Seleccione una empresa de vivero autorizada."))
        locations = self.env["stock.location"].search([
            ("company_id", "=", self.company_id.id), ("usage", "=", "internal"),
            ("step_nursery_tray_capacity", ">", 0),
        ])
        if self.location_id:
            if self.location_id not in locations:
                raise UserError(_("Seleccione una nave o mesón con capacidad de la compañía actual."))
            locations = self.location_id
        self = self.with_context(allowed_company_ids=self.company_id.ids)
        periods, start, stop = self._dates()
        actuals = self._recorded_trays(start, stop)
        planned = self._planned_trays(periods)
        days = 7 if self.period == "week" else 30
        capacities = {location.id: location.step_nursery_tray_capacity * days for location in locations}
        totals = defaultdict(float)
        planned_totals = defaultdict(int)
        details = []
        for key in actuals.keys() | planned.keys():
            period, location_id, partner_id, species_id = key
            actual_qty = actuals.get(key, 0)
            planned_qty = planned.get(key, 0)
            totals[(period, location_id)] += actual_qty
            planned_totals[(period, location_id)] += planned_qty
            details.append({
                "wizard_id": self.id, "line_kind": "detail", "period_date": period, "location_id": location_id,
                "partner_id": partner_id, "species_id": species_id, "tray_qty": actual_qty,
                "planned_tray_qty": planned_qty, "capacity_qty": capacities.get(location_id, 0),
            })
        summary = []
        for period in periods:
            for location_id, capacity in capacities.items():
                summary.append({
                    "wizard_id": self.id, "line_kind": "summary", "period_date": period, "location_id": location_id,
                    "tray_qty": totals.pop((period, location_id), 0),
                    "planned_tray_qty": planned_totals.pop((period, location_id), 0), "capacity_qty": capacity,
                })
                # One baseline supports locations without activity in comparative views.
                details.append({
                    "wizard_id": self.id, "line_kind": "baseline", "period_date": period,
                    "location_id": location_id, "capacity_qty": capacity,
                })
        summary.extend({
            "wizard_id": self.id, "line_kind": "summary", "period_date": period,
            "location_id": location_id, "tray_qty": totals.get((period, location_id), 0),
            "planned_tray_qty": planned_totals.get((period, location_id), 0),
        } for period, location_id in totals.keys() | planned_totals.keys())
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


class NurseryOccupancyLine(models.TransientModel):
    _name = "step.nursery.occupancy.line"
    _description = "Ocupación de vivero por período y ubicación"
    _rec_name = "location_id"
    _order = "period_date, location_id, partner_id, species_id"

    wizard_id = fields.Many2one("step.nursery.occupancy", required=True, ondelete="cascade", index=True)
    line_kind = fields.Selection([("summary", "Resumen"), ("detail", "Registro"), ("baseline", "Capacidad")], required=True)
    period_date = fields.Date(string="Fecha de ocupación", required=True)
    location_id = fields.Many2one("stock.location", string="Nave o mesón")
    partner_id = fields.Many2one("res.partner", string="Cliente")
    species_id = fields.Many2one("step.especie", string="Especie")
    tray_qty = fields.Float(string="Bandejas reales", digits="Product Unit of Measure")
    planned_tray_qty = fields.Integer(
        string="Bandejas planificadas",
        help="Bandejas de la ocupación planificada de las MO, multiplicadas por los días del intervalo incluidos en el período.",
    )
    capacity_qty = fields.Integer(string="Bandejas máximas")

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
        capacity_groups = tuple(dict.fromkeys((*groupby, "wizard_id", "location_id", "period_date:day")))
        totals = defaultdict(int)
        for row in super()._read_group(domain, capacity_groups, ("capacity_qty:max",)):
            totals[row[:len(groupby)]] += row[-1] or 0
        position = len(groupby) + aggregates.index("capacity_qty:sum")
        return [row[:position] + (totals[row[:len(groupby)]],) + row[position + 1:] for row in groups]
