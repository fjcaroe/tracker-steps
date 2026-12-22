import base64
from collections import defaultdict
from datetime import date
from io import BytesIO
from math import isfinite

import xlsxwriter

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, ValidationError


class NurseryIrrigation(models.Model):
    _inherit = "step.agriculture.irrigation"

    step_nursery_recommended_by_id = fields.Many2one("hr.employee", string="Recomendado por", ondelete="restrict")
    step_nursery_recommended_on = fields.Date(string="Fecha recomendación")
    step_nursery_objective_id = fields.Many2one("step.agriculture.pest", string="Objetivo específico", ondelete="restrict")


class NurseryIrrigationWater(models.Model):
    _inherit = "step.agriculture.irrigation.water"

    step_nursery_area_ha = fields.Float(string="Superficie aplicada (ha)", digits=(16, 6))
    step_nursery_variety_id = fields.Many2one("step.variedad", string="Variedad", ondelete="restrict")

    @api.constrains("step_nursery_area_ha", "step_nursery_variety_id")
    def _check_field_book_details(self):
        for water in self.filtered(lambda row: row.irrigation_id.step_nursery_fertigation):
            if not isfinite(water.step_nursery_area_ha) or water.step_nursery_area_ha < 0:
                raise ValidationError(_("Indique una superficie aplicada válida."))
            if water.step_nursery_variety_id and water.step_nursery_variety_id.especie_id not in water.step_nursery_workorder_id.production_id.step_nursery_plan_ids.cycle_id.species_id:
                raise ValidationError(_("La variedad debe corresponder a la especie de la OT."))

    @api.onchange("step_nursery_bench_id")
    def _onchange_nursery_area(self):
        self.step_nursery_area_ha = self.step_nursery_bench_id.step_nursery_area_m2 / 10000


class NurseryIrrigationProduct(models.Model):
    _inherit = "step.agriculture.irrigation.product"

    step_nursery_ingredient_id = fields.Many2one("step.agriculture.active.ingredient", string="Sustancia activa aplicada", readonly=True, ondelete="restrict")
    step_nursery_aptitude_id = fields.Many2one("step.agriculture.pesticide.aptitude", string="Aptitud aplicada", readonly=True, ondelete="restrict")


class FieldBook(models.TransientModel):
    _name = "step.nursery.field.book"
    _description = "Cuaderno de campo BPA del vivero"

    company_id = fields.Many2one("res.company", string="Empresa", required=True, default=lambda self: self.env.company)
    date_from = fields.Date(string="Desde", required=True, default=lambda self: fields.Date.context_today(self).replace(day=1))
    date_to = fields.Date(string="Hasta", required=True, default=fields.Date.context_today)
    book = fields.Selection([("fertigation", "Fertirriego"), ("foliar", "Aplicaciones fitosanitarias")],
                            string="Cuaderno", required=True, default="fertigation")
    file_data = fields.Binary(attachment=False, readonly=True)
    file_name = fields.Char(readonly=True)

    def _check_book_access(self):
        self.ensure_one()
        if (not self.env.user.has_group("step_nursery_operations.group_nursery_operator")
                or self.company_id not in self.env.companies or not self.company_id.step_nursery_company):
            raise AccessError(_("Seleccione una empresa de vivero habilitada."))
        if self.date_from > self.date_to:
            raise ValidationError(_("La fecha inicial debe ser anterior o igual a la final."))

    def _names(self, records):
        return ", ".join(records.mapped("display_name"))

    def _foliar_data(self):
        records = self.env["step.agriculture.application"].search([
            ("step_nursery_foliar", "=", True), ("company_id", "=", self.company_id.id),
            ("state", "in", ["status2", "status3", "Contabilizado"]), ("date", "<=", self.date_to),
        ], order="date, step_nursery_started_at, id")
        totals = defaultdict(int)
        for application in records:
            for product in application.product_ids.step_nursery_product_id:
                key = (application.step_nursery_production_id.id, application.step_nursery_season_id.id, product.id)
                totals[key] += 1
        headers = [
            "Especie", "Variedad", "Orden de trabajo", "MO", "Lote", "Fecha aplicación", "Válvula de riego",
            "Sector", "Ubicación", "Superficie (ha)", "Temporada", "Producto", "Ingrediente activo",
            "Objetivo general", "Objetivo específico", "Clasificación", "Dosis / 100 L", "UdM",
            "Mojamiento real (L)", "Mojamiento / ha (L)", "Cantidad producto total", "Cantidad / ha",
            "Equipo / máquina", "Recomendado por", "Fecha recomendación", "Tipo de aplicación", "Forma de aplicación",
            "Dosificador", "Aplicador", "Hora inicio", "Hora término", "Condiciones meteorológicas",
            "Reingreso (h)", "Carencia etiqueta (días)", "Carencia EEUU (días)", "Carencia UE (días)",
            "Carencia más restrictiva (días)", "Liberación del lote", "Aplicaciones por MO y temporada", "Referencia",
            "Estado fenológico", "Lote insumo", "Origen del insumo", "Capacidad del equipo (L)",
            "Bandejas cubiertas", "L por 1.000 bandejas", "Total según dosis", "Insumo por 1.000 bandejas",
            "Base de consumo",
        ]
        tz = self.company_id.resource_calendar_id.tz or "America/Santiago"
        def local(value):
            return fields.Datetime.context_timestamp(self.with_context(tz=tz), value) if value else None
        rows = []
        for app in records.filtered(lambda record: record.date >= self.date_from):
            for line in app.product_ids:
                key = (app.step_nursery_production_id.id, app.step_nursery_season_id.id, line.step_nursery_product_id.id)
                location = app.step_nursery_bench_id
                start, end = local(app.step_nursery_started_at), local(app.step_nursery_finished_at)
                release = local(app.step_nursery_withholding_until)
                rows.append([
                    app.especie_1_id.display_name, app.step_nursery_variety_id.display_name,
                    app.step_nursery_workorder_id.step_nursery_reference, app.step_nursery_production_id.name,
                    app.step_nursery_production_id.lot_producing_id.name, app.date,
                    location.step_nursery_irrigation_valve_id.display_name, app.sector_id.display_name, location.complete_name,
                    app.total_hectreas, app.step_nursery_season_id.display_name, line.step_nursery_product_id.display_name,
                    line.step_nursery_ingredient_id.display_name, app.tipo_de_aplicacin_id.display_name,
                    (line.objetivo_plaga_id or app.objetivo_aplicacin_id).display_name, line.step_nursery_aptitude_id.display_name,
                    line.dosis_100_lts, line.step_nursery_uom_id.display_name, app.step_nursery_water_liters,
                    app.mojamiento_por_h, line.step_nursery_actual_qty, line.dosis_por_ha,
                    app.step_nursery_equipment_id.display_name, app.step_nursery_recommended_by_id.display_name,
                    app.step_nursery_recommended_on, app.tipo_de_aplicacin_id.display_name,
                    app.forma_de_aplicar_id.display_name, app.step_nursery_doser_id.display_name,
                    app.trabajador_id.display_name, start.strftime("%H:%M") if start else "", end.strftime("%H:%M") if end else "",
                    app.step_nursery_weather, line.step_nursery_reentry_hours, line.step_nursery_label_days,
                    line.step_nursery_us_days, line.step_nursery_eu_days, line.step_nursery_restrictive_days,
                    release.strftime("%d-%m-%Y %H:%M") if release else "", totals[key], app.name,
                    app.step_nursery_phenological_id.display_name, line.step_nursery_lot_id.name,
                    line.step_nursery_source_id.complete_name, app.step_nursery_spray_capacity or None,
                    app.step_nursery_sprayed_trays or None, app.step_nursery_liters_per_thousand or None,
                    line.step_nursery_dose_qty, line.step_nursery_per_thousand or None,
                    "Dosis confirmada" if line.step_nursery_use_dose else "Cantidad informada",
                ])
        return headers, rows

    def _fertigation_data(self):
        records = self.env["step.agriculture.irrigation"].search([
            ("step_nursery_fertigation", "=", True), ("company_id", "=", self.company_id.id),
            ("state", "in", ["status2", "status3"]), ("fecha_aplicacin", ">=", self.date_from),
            ("fecha_aplicacin", "<=", self.date_to),
        ], order="fecha_aplicacin, id")
        headers = [
            "Especie", "Orden de trabajo", "MO", "Lote", "Fecha aplicación", "Sector", "Ubicación", "Variedad",
            "Superficie (ha)", "Temporada", "Producto", "Ingrediente activo", "Objetivo general",
            "Objetivo específico", "Clasificación", "Dosis / 100 L", "UdM", "Dosis aplicada / ha",
            "Cantidad real aplicada", "Recomendado por", "Fecha recomendación", "Máquina",
            "Litros agua", "Aplicador", "Referencia", "Lote insumo", "Origen del insumo", "Estanque", "Distribución",
        ]
        rows = []
        for app in records:
            for water in app.water_ids:
                order = water.step_nursery_workorder_id
                plan = order.production_id.step_nursery_plan_ids
                area = water.step_nursery_area_ha
                for line in list(app.product_ids) or [self.env["step.agriculture.irrigation.product"]]:
                    actual = (line.step_nursery_total * water.litros_de_agua / app.step_nursery_liters
                              if line and app.step_nursery_liters else 0)
                    rows.append([
                        self._names(plan.cycle_id.species_id), order.step_nursery_reference, order.production_id.name,
                        order.production_id.lot_producing_id.name, app.fecha_aplicacin,
                        water.step_nursery_sector_snapshot_id.display_name, water.step_nursery_bench_id.complete_name,
                        water.step_nursery_variety_id.display_name, area or None, self._names(plan.cycle_id.season_id),
                        line.step_nursery_product_id.display_name if line else "Sólo riego",
                        line.step_nursery_ingredient_id.display_name if line else "",
                        app.tipo_de_aplicacin_id.display_name, app.step_nursery_objective_id.display_name,
                        line.step_nursery_aptitude_id.display_name if line else "",
                        line.step_nursery_effective_dose / 10 if line else None, line.step_nursery_uom_id.display_name if line else "",
                        actual / area if area and line else None, actual if line else None,
                        app.step_nursery_recommended_by_id.display_name, app.step_nursery_recommended_on,
                        app.step_nursery_equipment_id.display_name, water.litros_de_agua, app.responsaable_id.display_name,
                        app.name, line.step_nursery_lot_id.name if line else "",
                        line.step_nursery_source_id.complete_name if line else "",
                        line.step_nursery_tank_id.display_name if line else "",
                        ("Proporcional a litros" if len(app.water_ids) > 1 else "Destino único") if line else "",
                    ])
        return headers, rows

    def action_export(self):
        self._check_book_access()
        headers, rows = self._fertigation_data() if self.book == "fertigation" else self._foliar_data()
        title = "Aplicación vía riego" if self.book == "fertigation" else "Aplicación fitosanitaria"
        output = BytesIO()
        with xlsxwriter.Workbook(output, {"in_memory": True, "strings_to_formulas": False, "strings_to_urls": False}) as workbook:
            sheet = workbook.add_worksheet(title)
            heading = workbook.add_format({"bold": True, "font_color": "white", "bg_color": "#355D48", "text_wrap": True, "valign": "vcenter"})
            dates = workbook.add_format({"num_format": "dd-mm-yyyy"})
            numeric = workbook.add_format({"num_format": "#,##0.######"})
            sheet.write(0, 0, self.company_id.name)
            sheet.write(1, 0, title)
            sheet.write(2, 0, self.date_from, dates)
            sheet.write(2, 1, self.date_to, dates)
            sheet.write_row(4, 0, headers, heading)
            sheet.set_row(4, 34)
            for col, label in enumerate(headers):
                sheet.set_column(col, col, max(16, min(29, len(label) + 2)))
            for row_index, row in enumerate(rows, 5):
                for col, value in enumerate(row):
                    if value is None or value is False:
                        continue
                    fmt = dates if isinstance(value, date) else numeric if isinstance(value, (int, float)) else None
                    sheet.write(row_index, col, value, fmt)
            sheet.freeze_panes(5, 5)
            sheet.autofilter(4, 0, 4 + len(rows), len(headers) - 1)
        self.write({"file_data": base64.b64encode(output.getvalue()), "file_name": f"cuaderno-{self.book}-{self.date_from}-{self.date_to}.xlsx"})
        return {"type": "ir.actions.act_url", "url": f"/web/content/{self._name}/{self.id}/file_data/{self.file_name}?download=true", "target": "self"}
