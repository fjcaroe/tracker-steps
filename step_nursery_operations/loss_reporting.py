from collections import defaultdict

from odoo import _, fields, models
from odoo.exceptions import AccessError, UserError

from .operational_panel import STAGES


class NurseryLossReport(models.TransientModel):
    _name = "step.nursery.loss.report"
    _description = "Detalle de mermas por etapa de vivero"

    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company, readonly=True)
    production_id = fields.Many2one("mrp.production", string="Orden de fabricación")
    date_from = fields.Date(string="Desde")
    date_to = fields.Date(string="Hasta", default=lambda self: fields.Date.context_today(self))
    line_ids = fields.One2many("step.nursery.loss.line", "report_id")

    def _check_loss_access(self):
        self.ensure_one()
        if (self.company_id != self.env.company or not self.company_id.step_nursery_company
                or not self.env.user.has_group("step_nursery_operations.group_nursery_operator")
                or not self.env.user.has_group("account.group_account_user")):
            raise AccessError(_("Se requiere acceso a Vivero y Contabilidad para analizar el costo de la merma."))
        if self.date_from and self.date_to and self.date_from > self.date_to:
            raise UserError(_("La fecha Desde debe ser anterior o igual a Hasta."))

    def _stage_costs(self, production):
        actual = defaultdict(float)
        standard = defaultdict(float)
        for move in production.move_raw_ids.filtered(lambda move: move.state != "cancel"):
            operation = move.workorder_id.operation_id or move.operation_id
            stage = operation._nursery_panel_stage() or "substrate"
            standard[stage] += move.step_nursery_standard_component_total
            if move.state == "done":
                actual[stage] -= sum(move.stock_valuation_layer_ids.mapped("value"))
        for order in production.workorder_ids.filtered(lambda work: work.state != "cancel"):
            stage = order.step_nursery_kpi_stage or "sort"
            standard[stage] += order.step_nursery_standard_stage_total
            if order.state == "done":
                actual[stage] += order._cal_cost()
        return actual, standard

    def _observations(self, production):
        observations = defaultdict(list)
        sowing = production.workorder_ids.filtered(lambda work: work.step_nursery_kpi_stage == "sow" and work._nursery_total_seeds_used())
        for order in sowing:
            records = order.time_ids.filtered(lambda line: line.step_nursery_tray_qty > 0 and line.date_end)
            if records and all(line.step_nursery_tray_product_id.step_nursery_tray_cells for line in records):
                cells = sum(line.step_nursery_tray_qty * line.step_nursery_tray_product_id.step_nursery_tray_cells for line in records)
                used = order._nursery_total_seeds_used()
                if used >= cells:
                    observations["sow"].append((max(records.mapped("date_end")), used, used - cells, "plant"))
        if len(observations["sow"]) > 1:
            rows = observations["sow"]
            observations["sow"] = [(max(row[0] for row in rows), sum(row[1] for row in rows), sum(row[2] for row in rows), "plant")]
        for event in production.step_nursery_event_ids.filtered(lambda event: event.kind == "germination" and event.sample_count):
            # An explicit lot sample of a mixed seed batch does not describe the complete production.
            if event.step_nursery_seed_lot_id and len(production._nursery_seed_lots()) > 1:
                continue
            observations["germination"].append((event.performed_at, event.sample_count,
                event.sample_count - event.germinated_count, "plant"))
        measurements = self.env["step.nursery.quality.measurement"].search([
            ("production_id", "=", production.id), ("check_id.quality_state", "in", ["pass", "fail"]),
        ])
        for line in measurements:
            check = line.check_id
            operation = check.workorder_id.operation_id or check.operation_id
            stage = operation._nursery_panel_stage()
            configuration = line._nursery_point_variable()
            basis = line.measurement_uom_id.step_quality_basis
            if not stage or stage == "sow" or basis not in ("plant", "tray") or check.step_nursery_quality_product_mismatch:
                continue
            if not configuration.step_nursery_loss_count and not (stage == "grow" and line.step_nursery_mortality_recorded):
                continue
            sample = line.sample_plants if basis == "plant" else line.sample_trays
            loss = line.step_nursery_dead_plants if stage == "grow" and line.step_nursery_mortality_recorded else line.failure_qty
            if sample and check.control_date:
                observations[stage].append((check.control_date, sample, loss, basis))
        return {stage: max(rows, key=lambda row: row[0]) for stage, rows in observations.items() if rows}

    def _loss_rows(self, production):
        actual, standard = self._stage_costs(production)
        observed = self._observations(production)
        trays, plants = production._step_nursery_quality_totals()
        available = plants
        measured_population = False
        cost_actual = cost_standard = prior_actual = prior_standard = 0.0
        rows = []
        for stage, title in STAGES:
            cost_actual += actual[stage]
            cost_standard += standard[stage]
            observation = observed.get(stage)
            if not observation:
                continue
            date, sample, failures, basis = observation
            if stage == "sow":
                available = sample
                measured_population = True
            population = available if basis == "plant" else trays
            if not population or sample > population:
                # Preserve the observed sample with no unsupported extrapolation or cost.
                estimated, valid, fraction = 0.0, False, 0.0
            else:
                fraction = failures / sample
                estimated = population * fraction
                valid = True
            loss_actual = max(0, cost_actual - prior_actual) * fraction if valid else 0.0
            loss_standard = max(0, cost_standard - prior_standard) * fraction if valid else 0.0
            day = fields.Date.context_today(self, date)
            if (not self.date_from or day >= self.date_from) and (not self.date_to or day <= self.date_to):
                rows.append({"report_id": self.id, "production_id": production.id, "date": day, "stage": stage,
                             "sample_qty": sample, "failure_qty": failures, "failure_rate": failures / sample,
                             "population_qty": population, "estimated_loss_qty": estimated, "basis": basis,
                             "method": "count" if valid and sample == population and measured_population and basis == "plant" else "sample" if valid else "incomplete",
                             "actual_loss_cost": loss_actual, "standard_loss_cost": loss_standard})
            if valid:
                prior_actual += loss_actual
                prior_standard += loss_standard
                if basis == "plant":
                    available -= estimated
                    measured_population = measured_population and sample == population
        return rows

    def action_open(self):
        self._check_loss_access()
        orders = self.env["mrp.production"].search([
            ("company_id", "=", self.company_id.id), ("step_is_nursery_manufacturing", "=", True),
            ("state", "!=", "cancel"),
            *([("id", "=", self.production_id.id)] if self.production_id else []),
        ])
        values = [row for production in orders for row in self._loss_rows(production)]
        self.line_ids.unlink()
        self.env["step.nursery.loss.line"].create(values)
        return {"type": "ir.actions.act_window", "name": _("Detalle de mermas por etapa"),
                "res_model": "step.nursery.loss.line", "view_mode": "list,pivot",
                "views": [(self.env.ref("step_nursery_operations.view_nursery_loss_list").id, "list"),
                          (self.env.ref("step_nursery_operations.view_nursery_loss_pivot").id, "pivot")],
                "domain": [("report_id", "=", self.id)]}


class NurseryLossLine(models.TransientModel):
    _name = "step.nursery.loss.line"
    _description = "Merma informativa de una etapa"
    _order = "date, production_id, id"

    report_id = fields.Many2one("step.nursery.loss.report", required=True, ondelete="cascade")
    company_id = fields.Many2one(related="report_id.company_id")
    currency_id = fields.Many2one(related="company_id.currency_id")
    production_id = fields.Many2one("mrp.production", string="Fabricación", required=True)
    lot_id = fields.Many2one(related="production_id.lot_producing_id", string="Lote")
    product_id = fields.Many2one(related="production_id.product_id", string="Producto", store=True)
    date = fields.Date(string="Fecha de control")
    stage = fields.Selection(STAGES, string="Etapa")
    basis = fields.Selection([("plant", "Plantas"), ("tray", "Bandejas")], string="Unidad")
    method = fields.Selection([("count", "Conteo completo"), ("sample", "Estimación por muestra"),
                               ("incomplete", "Población no conciliada")], string="Origen del cálculo")
    sample_qty = fields.Float(string="Muestra")
    failure_qty = fields.Float(string="Fallas observadas")
    failure_rate = fields.Float(string="% de falla")
    population_qty = fields.Float(string="Población base")
    estimated_loss_qty = fields.Float(string="Merma calculada")
    actual_loss_cost = fields.Monetary(string="Costo informativo real acumulado")
    standard_loss_cost = fields.Monetary(string="Costo informativo estándar")
