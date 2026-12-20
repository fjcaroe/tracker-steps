from collections import defaultdict

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.tools import float_compare


_BUDGET_BUILD = object()


class NurseryBudgetReport(models.TransientModel):
    _name = "step.nursery.budget.report"
    _description = "Consulta de presupuesto y materiales de vivero"

    company_id = fields.Many2one("res.company", default=lambda self: self.env.company, required=True, readonly=True)
    kind = fields.Selection([("budget", "Presupuesto de siembra"), ("materials", "Materiales"),
                             ("program_budget", "Presupuesto general"), ("program_materials", "Presupuesto de materiales")],
                            required=True, readonly=True, default="budget")
    season_id = fields.Many2one("step.temporada", string="Temporada")
    date_from = fields.Date(string="Desde")
    date_to = fields.Date(string="Hasta")
    line_ids = fields.One2many("step.nursery.budget.line", "report_id", readonly=True)
    current_only = fields.Boolean(string="Solo programas vigentes",
                                  help="Sin marcar, considera la última versión validada o vigente de cada programa.")

    def _program_rows(self):
        programs = self.env["step.nursery.sales.program"].search([
            ("company_id", "=", self.company_id.id),
            ("state", "in", ["current"] if self.current_only else ["validated", "current"]),
        ], order="series_code, version desc")
        newest = {}
        for program in programs:
            newest.setdefault(program.series_code, program)
        rows = []
        for program in newest.values():
            if self.season_id and program.season_id != self.season_id:
                continue
            for line in program.line_ids.filtered("tray_qty"):
                if (self.date_from and line.week_start < self.date_from
                        or self.date_to and line.week_start > self.date_to):
                    continue
                materials, stages = line._budget_values()
                values = {
                    "report_id": self.id, "program_line_id": line.id, "product_id": line.product_id.id,
                    "partner_id": program.partner_id.id, "species_id": program.species_id.id,
                    "season_id": program.season_id.id, "market_id": program.market_id.id,
                    "seller_id": program.user_id.id, "program_type": program.program_type,
                    "planned_date": line.week_start, "tray_qty": line.tray_qty, "plant_qty": line.plant_qty,
                }
                missing_cost = any(not cost for _, _, _, cost, _ in materials)
                if self.kind == "program_materials":
                    for product, location, quantity, cost, amount in materials:
                        rows.append(dict(values, material_id=product.id, uom_id=product.uom_id.id,
                                         quantity=quantity, amount=amount, missing_cost=not cost))
                else:
                    rows.append(dict(values, concept=_("Venta neta"), amount=line.amount_company))
                    rows.append(dict(values, concept=_("Materiales"),
                                     amount=-sum(row[-1] for row in materials), missing_cost=missing_cost))
                    for operation, amount in stages:
                        rows.append(dict(values, concept=operation.name, operation_id=operation.id, amount=-amount))
        return rows

    def _source_values(self, forecast, production, operation, *, material=False):
        plans = production.step_nursery_plan_ids.filtered(lambda plan: plan.order_id == forecast.sale_id)
        species = plans.cycle_id.species_id
        seasons = plans.cycle_id.season_id
        date = False
        if operation:
            starts = set(plans.stage_ids.filtered(lambda stage: stage.operation_id == operation).mapped("start_date"))
            if len(starts) == 1:
                date = starts.pop()
        elif material and production.date_start:
            date = fields.Date.context_today(self, production.date_start)
        return {
            "report_id": self.id, "forecast_id": forecast.id, "production_id": production.id,
            "partner_id": forecast.partner_id.id, "product_id": production.product_id.id,
            "species_id": species.id if len(species) == 1 else False,
            "season_id": seasons.id if len(seasons) == 1 else False,
            "operation_id": operation.id, "planned_date": date,
        }

    def _stale_forecast(self, forecast):
        raise UserError(_("Actualice los resultados y materiales del Forecast %s antes de consultar este informe. "
                          "Sus cantidades o costos estándar ya no coinciden con las órdenes vinculadas.",
                          forecast.display_name))

    def _budget_rows(self, forecast, orders):
        moves = orders.move_raw_ids.filtered(lambda move: move.state != "cancel")
        workorders = orders.workorder_ids.filtered(lambda work: work.state != "cancel")
        material = forecast.result_ids.filtered(lambda row: row.sequence == 20)
        material_total = sum(moves.mapped("step_nursery_standard_component_total"))
        if len(material) != 1 or forecast.currency_id.compare_amounts(
                material.standard_amount, forecast._company_amount(material_total)):
            self._stale_forecast(forecast)
        rows = []
        for move in moves:
            values = self._source_values(forecast, move.raw_material_production_id, move.operation_id, material=True)
            rows.append(dict(values, concept=_("Materiales"), amount=move.step_nursery_standard_component_total))
        result = forecast.result_ids.filtered(lambda row: row.sequence == 30)
        grouped = workorders.grouped("operation_id")
        if len(result) != len(grouped) or set(result.mapped("operation_id").ids) != set(workorders.operation_id.ids):
            self._stale_forecast(forecast)
        for operation, work in grouped.items():
            expected = result.filtered(lambda row: row.operation_id == operation)
            standard = sum(work.mapped("step_nursery_standard_stage_total"))
            if len(expected) != 1 or forecast.currency_id.compare_amounts(
                    expected.standard_amount, forecast._company_amount(standard)):
                self._stale_forecast(forecast)
            for item in work:
                values = self._source_values(forecast, item.production_id, operation)
                rows.append(dict(values, concept=expected.name, amount=item.step_nursery_standard_stage_total))
        return rows

    def _material_rows(self, forecast, orders):
        moves = orders.move_raw_ids.filtered(lambda move: move.state != "cancel")
        grouped = moves.grouped(lambda move: (move.product_id, move.location_id))
        if set(grouped) != {(row.product_id, row.location_id) for row in forecast.material_ids}:
            self._stale_forecast(forecast)
        rows = []
        currency = forecast.company_id.currency_id
        rate_date = fields.Date.to_date(forecast.order_date)
        for line in forecast.material_ids:
            group = grouped[(line.product_id, line.location_id)]
            quantities = [move.product_uom._compute_quantity(move.product_uom_qty, line.uom_id, round=False)
                          for move in group]
            if float_compare(sum(quantities), line.standard_qty, precision_rounding=line.uom_id.rounding):
                self._stale_forecast(forecast)
            total = forecast.currency_id._convert(line.consumption_amount, currency, forecast.company_id,
                                                   rate_date, round=False)
            quantity_sum = sum(quantities)
            if not quantity_sum and not currency.is_zero(total):
                self._stale_forecast(forecast)
            # Allocate the saved valuation without repricing historical Forecast materials.
            allocated = 0.0
            for index, (move, quantity) in enumerate(zip(group, quantities)):
                value = total - allocated if index == len(group) - 1 else (
                    total * quantity / quantity_sum if quantity_sum else 0.0)
                allocated += value
                values = self._source_values(forecast, move.raw_material_production_id, move.operation_id, material=True)
                rows.append(dict(values, material_id=line.product_id.id, uom_id=line.uom_id.id,
                                 quantity=quantity, amount=value))
        return rows

    def action_open(self):
        self.ensure_one()
        self.check_access("write")
        if (self.company_id != self.env.company or not self.company_id.step_nursery_company
                or not self.env.user.has_group("step_nursery_operations.group_nursery_operator")
                or not self.env.user.has_group("account.group_account_user")):
            raise AccessError(_("Seleccione una empresa de vivero y use un perfil autorizado de Forecast."))
        if self.date_from and self.date_to and self.date_from > self.date_to:
            raise UserError(_("La fecha Desde debe ser anterior o igual a Hasta."))
        report = self.with_context(allowed_company_ids=self.company_id.ids,
                                   tz=self.env.context.get("tz") or self.env.user.tz or "America/Santiago")
        if report.kind in ("program_budget", "program_materials"):
            return report._open_program_report()
        states = ["valued"] if report.kind == "materials" else ["validated", "valued"]
        forecasts = report.env["step.nursery.forecast"].search([
            ("company_id", "=", report.company_id.id), ("sale_id.state", "=", "sale"), ("state", "in", states),
        ])
        rows = []
        calculate = report._material_rows if report.kind == "materials" else report._budget_rows
        for forecast in forecasts:
            orders = forecast._validated_orders()
            for row in calculate(forecast, orders):
                day = row["planned_date"]
                if report.season_id and row["season_id"] != report.season_id.id:
                    continue
                if report.date_from and (not day or day < report.date_from):
                    continue
                if report.date_to and (not day or day > report.date_to):
                    continue
                rows.append(row)
        report.line_ids.unlink()
        report.env["step.nursery.budget.line"].with_context(nursery_budget_build=_BUDGET_BUILD).create(rows)
        suffix = "materials" if report.kind == "materials" else "budget"
        prefix = "step_nursery_operations.view_nursery_" + suffix + "_"
        views = [(report.env.ref(prefix + mode).id, mode) for mode in ("pivot", "list")]
        return {
            "type": "ir.actions.act_window", "res_model": "step.nursery.budget.line",
            "name": _("Informe consolidado de materiales") if suffix == "materials" else _("Presupuesto de siembra"),
            "views": views,
            "search_view_id": report.env.ref(prefix + "search").id, "domain": [("report_id", "=", report.id)],
        }

    def _open_program_report(self):
        rows = self._program_rows()
        self.line_ids.unlink()
        self.env["step.nursery.budget.line"].with_context(nursery_budget_build=_BUDGET_BUILD).create(rows)
        prefix = "step_nursery_operations.view_nursery_" + self.kind + "_"
        title = _("Informe Presupuesto general") if self.kind == "program_budget" else _("Informe Presupuesto de materiales")
        if any(row.get("missing_cost") for row in rows):
            title += _(" (costos pendientes)")
        return {
            "type": "ir.actions.act_window", "res_model": "step.nursery.budget.line",
            "name": title,
            "views": [(self.env.ref(prefix + mode).id, mode) for mode in ("pivot", "list")],
            "search_view_id": self.env.ref(prefix + "search").id, "domain": [("report_id", "=", self.id)],
        }


class NurseryBudgetLine(models.TransientModel):
    _name = "step.nursery.budget.line"
    _description = "Detalle de presupuesto por Forecast y fabricación"
    _rec_name = "forecast_id"
    _order = "planned_date, production_id, id"

    report_id = fields.Many2one("step.nursery.budget.report", required=True, ondelete="cascade", index=True)
    company_id = fields.Many2one(related="report_id.company_id", store=True, index=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    forecast_id = fields.Many2one("step.nursery.forecast", string="Forecast", ondelete="cascade")
    production_id = fields.Many2one("mrp.production", string="Fabricación", ondelete="cascade")
    program_line_id = fields.Many2one("step.nursery.sales.program.line", string="Semana del programa", ondelete="cascade")
    program_id = fields.Many2one(related="program_line_id.program_id", store=True, string="Programa de ventas")
    seller_id = fields.Many2one("res.users", string="Vendedor")
    market_id = fields.Many2one("step.fruit.market", string="Mercado")
    program_type = fields.Selection([("general", "General"), ("maquila", "Maquila")], string="Tipo programa")
    tray_qty = fields.Integer(string="Bandejas")
    plant_qty = fields.Integer(string="Plantas")
    missing_cost = fields.Boolean(string="Costo presupuesto pendiente")
    partner_id = fields.Many2one("res.partner", string="Cliente")
    product_id = fields.Many2one("product.product", string="Producto (almácigos)")
    species_id = fields.Many2one("step.especie", string="Especie")
    season_id = fields.Many2one("step.temporada", string="Temporada")
    operation_id = fields.Many2one("mrp.routing.workcenter", string="Etapa")
    planned_date = fields.Date(string="Fecha planificada", help="Inicio de etapa del plan de siembra; para materiales sin etapa, inicio de la MO.")
    concept = fields.Char(string="Concepto o etapa")
    material_id = fields.Many2one("product.product", string="Material")
    uom_id = fields.Many2one("uom.uom", string="UdM")
    quantity = fields.Float(string="Cantidad planificada", digits="Product Unit of Measure")
    amount = fields.Monetary(string="Total estándar")

    @api.model
    def _read_group(self, domain, groupby=(), aggregates=(), having=(), offset=0, limit=None, order=None):
        groupby, aggregates = tuple(groupby), tuple(aggregates)
        groups = super()._read_group(domain, groupby, aggregates, having, offset, limit, order)
        measures = [measure for measure in ("tray_qty:sum", "plant_qty:sum") if measure in aggregates]
        if not measures:
            return groups
        # A program week contributes its volume once even when several concepts or materials match.
        unique_groups = tuple(dict.fromkeys((*groupby, "report_id", "program_line_id")))
        unique_measures = tuple(measure.replace(":sum", ":max") for measure in measures)
        totals = defaultdict(lambda: [0] * len(measures))
        for row in super()._read_group(domain, unique_groups, unique_measures):
            for index, quantity in enumerate(row[-len(measures):]):
                totals[row[:len(groupby)]][index] += quantity or 0
        result = []
        for row in groups:
            values = list(row)
            for index, measure in enumerate(measures):
                values[len(groupby) + aggregates.index(measure)] = totals[row[:len(groupby)]][index]
            result.append(tuple(values))
        return result

    @api.model_create_multi
    def create(self, values):
        if self.env.context.get("nursery_budget_build") is not _BUDGET_BUILD:
            raise AccessError(_("Genere el informe desde el asistente de presupuesto."))
        return super().create(values)

    def action_open_forecast(self):
        self.ensure_one()
        self.check_access("read")
        self.forecast_id.check_access("read")
        return {"type": "ir.actions.act_window", "res_model": "step.nursery.forecast",
                "res_id": self.forecast_id.id, "view_mode": "form", "views": [(False, "form")]}

    def action_open_program(self):
        self.ensure_one()
        self.check_access("read")
        self.program_id.check_access("read")
        return {"type": "ir.actions.act_window", "res_model": "step.nursery.sales.program",
                "res_id": self.program_id.id, "view_mode": "form", "views": [(False, "form")]}
