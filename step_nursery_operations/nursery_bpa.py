from datetime import timedelta
from math import isfinite

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tools import float_compare, float_round


_EXECUTING = object()
_EXECUTED = ("status2", "status3", "Contabilizado")


class NurseryOperation(models.Model):
    _inherit = "mrp.routing.workcenter"

    step_nursery_foliar_stage = fields.Boolean(string="Etapa de aplicaciones fitosanitarias")


class NurseryWorkorder(models.Model):
    _inherit = "mrp.workorder"

    step_nursery_foliar_stage = fields.Boolean(related="operation_id.step_nursery_foliar_stage", store=True)
    step_nursery_foliar_ids = fields.One2many(
        "step.agriculture.application", "step_nursery_workorder_id", string="Aplicaciones fitosanitarias",
    )

    def action_nursery_new_foliar(self):
        self.ensure_one()
        self.check_access("write")
        self._check_nursery_component_open()
        if not self.step_nursery_foliar_stage or self.company_id != self.env.company:
            raise UserError(_("Seleccione una OT de aplicaciones de la empresa activa."))
        return {
            "type": "ir.actions.act_window", "res_model": "step.agriculture.application",
            "name": _("Nueva aplicación"), "target": "current",
            "views": [(self.env.ref("step_nursery_operations.view_nursery_foliar_form").id, "form")],
            "context": {"default_step_nursery_foliar": True, "default_step_nursery_workorder_id": self.id,
                        "default_company_id": self.company_id.id},
        }

    def _nursery_foliar_locations(self):
        self.ensure_one()
        plans = self.production_id.step_nursery_plan_ids
        return plans.bench_id | plans.slot_ids.bench_id | plans.filtered(lambda plan: not plan.bench_id).greenhouse_id


class NurseryFoliar(models.Model):
    _inherit = "step.agriculture.application"

    step_nursery_foliar = fields.Boolean(string="Aplicación de vivero", copy=False, index=True)
    step_nursery_workorder_id = fields.Many2one("mrp.workorder", string="OT", copy=False, ondelete="restrict", index=True)
    step_nursery_production_id = fields.Many2one(related="step_nursery_workorder_id.production_id", string="MO", store=True)
    step_nursery_available_location_ids = fields.Many2many("stock.location", compute="_compute_nursery_locations")
    step_nursery_bench_id = fields.Many2one("stock.location", string="Ubicación", ondelete="restrict")
    step_nursery_variety_id = fields.Many2one("step.variedad", string="Variedad", ondelete="restrict")
    step_nursery_season_id = fields.Many2one("step.temporada", string="Temporada", ondelete="restrict")
    step_nursery_phenological_id = fields.Many2one("step.agriculture.phenological.stage", string="Estado fenológico", ondelete="restrict")
    step_nursery_recommended_by_id = fields.Many2one("hr.employee", string="Recomendado por", ondelete="restrict")
    step_nursery_recommended_on = fields.Date(string="Fecha recomendación")
    step_nursery_equipment_id = fields.Many2one("maintenance.equipment", string="Equipo", ondelete="restrict")
    step_nursery_doser_id = fields.Many2one("hr.employee", string="Dosificador", ondelete="restrict")
    step_nursery_started_at = fields.Datetime(string="Inicio de aplicación", default=fields.Datetime.now)
    step_nursery_finished_at = fields.Datetime(string="Término de aplicación")
    step_nursery_water_liters = fields.Float(string="Mojamiento real (L)", digits=(16, 3))
    step_nursery_spray_capacity = fields.Float(string="Capacidad del equipo (L)", digits=(16, 3), copy=False)
    step_nursery_sprayed_trays = fields.Integer(string="Bandejas cubiertas", copy=False)
    step_nursery_liters_per_thousand = fields.Float(
        string="L por 1.000 bandejas", compute="_compute_nursery_coverage", digits=(16, 3),
    )
    step_nursery_weather = fields.Char(string="Condiciones meteorológicas")
    step_nursery_reentry_until = fields.Datetime(string="Reingreso permitido desde", readonly=True, copy=False)
    step_nursery_withholding_until = fields.Datetime(string="Carencia hasta", readonly=True, copy=False)
    step_nursery_material_move_ids = fields.One2many("stock.move", "step_nursery_foliar_id", string="Consumos OT")

    @api.onchange("step_nursery_equipment_id")
    def _onchange_nursery_spray_equipment(self):
        self.step_nursery_spray_capacity = self.step_nursery_equipment_id.step_nursery_spray_capacity

    @api.depends("step_nursery_water_liters", "step_nursery_sprayed_trays")
    def _compute_nursery_coverage(self):
        for app in self:
            trays = app.step_nursery_sprayed_trays
            app.step_nursery_liters_per_thousand = app.step_nursery_water_liters * 1000 / trays if trays > 0 else 0

    @api.depends("step_nursery_workorder_id")
    def _compute_nursery_locations(self):
        for record in self:
            record.step_nursery_available_location_ids = (
                record.step_nursery_workorder_id._nursery_foliar_locations() if record.step_nursery_workorder_id else False
            )

    @api.onchange("step_nursery_workorder_id")
    def _onchange_nursery_workorder(self):
        order = self.step_nursery_workorder_id
        plans = order.production_id.step_nursery_plan_ids
        species = plans.cycle_id.species_id
        seasons = plans.cycle_id.season_id
        self.especie_1_id = species if len(species) == 1 else False
        self.step_nursery_season_id = seasons if len(seasons) == 1 else False
        locations = order._nursery_foliar_locations() if order else self.env["stock.location"]
        self.step_nursery_bench_id = locations if len(locations) == 1 else False

    @api.onchange("step_nursery_bench_id")
    def _onchange_nursery_bench(self):
        self.sector_id = self.step_nursery_bench_id.step_nursery_irrigation_sector_id
        self.total_hectreas = self.step_nursery_bench_id.step_nursery_area_m2 / 10000

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get("step_nursery_foliar", self.env.context.get("default_step_nursery_foliar")):
                if not self.env.su and not self.env.user.has_group("step_nursery_operations.group_nursery_operator"):
                    raise AccessError(_("Se requiere permiso de Operación de vivero."))
                if vals.get("state", "status1") != "status1" or {
                    "step_nursery_material_move_ids", "step_nursery_reentry_until", "step_nursery_withholding_until",
                } & vals.keys():
                    raise ValidationError(_("Cree la aplicación en estado ingresado y utilice Registrar aplicación."))
        return super().create(vals_list)

    def _lock_nursery_foliar(self):
        if self:
            self.env.cr.execute("SELECT id FROM step_agriculture_application WHERE id IN %s ORDER BY id FOR UPDATE", (tuple(self.ids),))
            self.invalidate_recordset()

    def write(self, vals):
        if self.env.context.get("nursery_foliar_execution") is not _EXECUTING:
            self._lock_nursery_foliar()
            nursery = self.filtered("step_nursery_foliar")
            if ("step_nursery_foliar" in vals or (nursery and (
                {"state", "step_nursery_material_move_ids", "step_nursery_reentry_until", "step_nursery_withholding_until"} & vals.keys()
                or (nursery.filtered(lambda row: row.state != "status1") and set(vals) - {"notes", "message_follower_ids"})
            ))):
                raise ValidationError(_("Las aplicaciones registradas conservan sus datos y consumos originales."))
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_nursery_foliar(self):
        self._lock_nursery_foliar()
        if self.filtered(lambda row: row.step_nursery_foliar and row.state != "status1"):
            raise ValidationError(_("Conserve la aplicación registrada para trazabilidad."))

    def _check_nursery_foliar_ready(self):
        self.ensure_one()
        order, location = self.step_nursery_workorder_id, self.step_nursery_bench_id
        if (not self.step_nursery_foliar or self.state != "status1" or not self.company_id.step_nursery_company or not order
                or order.company_id != self.company_id or not order.step_nursery_foliar_stage
                or location not in order._nursery_foliar_locations() or location.company_id != self.company_id):
            raise ValidationError(_("Seleccione una OT de aplicaciones fitosanitarias y una ubicación de su MO."))
        order._check_nursery_component_open()
        plans = order.production_id.step_nursery_plan_ids
        if (not self.especie_1_id or self.especie_1_id not in plans.cycle_id.species_id
                or not self.step_nursery_season_id or self.step_nursery_season_id not in plans.cycle_id.season_id
                or (self.step_nursery_variety_id and self.step_nursery_variety_id.especie_id != self.especie_1_id)):
            raise ValidationError(_("Seleccione la especie, temporada y variedad que correspondan a la MO."))
        if not (self.forma_de_aplicar_id and self.tipo_de_aplicacin_id and self.objetivo_aplicacin_id
                and self.step_nursery_recommended_by_id and self.step_nursery_recommended_on and self.trabajador_id):
            raise ValidationError(_("Indique forma, tipo, objetivo, recomendación y aplicador."))
        employees = self.trabajador_id | self.step_nursery_recommended_by_id | self.step_nursery_doser_id
        if employees.filtered(lambda employee: employee.company_id != self.company_id):
            raise ValidationError(_("Seleccione trabajadores de la empresa de la aplicación."))
        if self.step_nursery_equipment_id.company_id and self.step_nursery_equipment_id.company_id != self.company_id:
            raise ValidationError(_("Seleccione un equipo de la empresa."))
        if (not isfinite(self.step_nursery_spray_capacity) or self.step_nursery_spray_capacity < 0
                or self.step_nursery_sprayed_trays < 0):
            raise ValidationError(_("Revise la capacidad del equipo y la cantidad de bandejas cubiertas."))
        start, end = self.step_nursery_started_at, self.step_nursery_finished_at
        if not start or not end or not start <= end <= fields.Datetime.now():
            raise ValidationError(_("Indique las horas reales de inicio y término de la aplicación."))
        applied_date = fields.Date.context_today(self.with_context(tz=self.company_id.resource_calendar_id.tz or "America/Santiago"), timestamp=start)
        if self.step_nursery_recommended_on > applied_date:
            raise ValidationError(_("La recomendación debe ser anterior o igual a la fecha de aplicación."))
        if not all(isfinite(value) and value > 0 for value in (self.total_hectreas, self.step_nursery_water_liters)) or not self.product_ids:
            raise ValidationError(_("Indique superficie, mojamiento real y productos aplicados."))
        for line in self.product_ids:
            line._check_nursery_foliar_product()
        return applied_date

    def action_nursery_execute_foliar(self):
        self.ensure_one()
        if not self.env.user.has_group("step_nursery_operations.group_nursery_operator") and not self.env.su:
            raise AccessError(_("Se requiere permiso de Operación de vivero."))
        self.check_access("write")
        self._lock_nursery_foliar()
        if self.step_nursery_foliar and self.state in _EXECUTED:
            return True
        order = self.step_nursery_workorder_id
        if order:
            self.env.cr.execute("SELECT id FROM mrp_production WHERE id=%s FOR UPDATE", (order.production_id.id,))
            self.env.cr.execute("SELECT id FROM mrp_workorder WHERE id=%s FOR UPDATE", (order.id,))
            order.invalidate_recordset()
            order.production_id.invalidate_recordset()
        applied_date = self._check_nursery_foliar_ready()
        for line in self.product_ids:
            product, quantity = line.step_nursery_product_id, line._nursery_spray_quantity()
            order._nursery_register_bpa_material(product, line.step_nursery_lot_id, quantity,
                                                {"step_nursery_foliar_id": self.id}, source=line.step_nursery_source_id)
            line.with_context(nursery_foliar_execution=_EXECUTING).write({
                "step_nursery_actual_qty": quantity,
                "step_nursery_ingredient_id": product.agriculture_active_ingredient_id.id,
                "step_nursery_aptitude_id": product.registration_aptitude_id.id,
                "step_nursery_reentry_hours": product.hrs_reingreso,
                "step_nursery_label_days": product.dia_carencia,
                "step_nursery_us_days": product.agriculture_us_withholding_days,
                "step_nursery_eu_days": product.agriculture_eu_withholding_days,
                "step_nursery_restrictive_days": max(product.dia_carencia, product.agriculture_us_withholding_days,
                                                     product.agriculture_eu_withholding_days, product.agriculture_max_withholding_days),
                "dosis_por_ha": quantity / self.total_hectreas,
                "consumo_terico": line.step_nursery_dose_qty,
            })
        end = self.step_nursery_finished_at
        self.with_context(nursery_foliar_execution=_EXECUTING).write({
            "state": "status2", "date": applied_date, "nmero_ot_bpa": order.step_nursery_reference,
            "sector_id": self.step_nursery_bench_id.step_nursery_irrigation_sector_id.id,
            "mojamiento_por_h": self.step_nursery_water_liters / self.total_hectreas,
            "hrs_total_aplicacin": (end - self.step_nursery_started_at).total_seconds() / 3600,
            "step_nursery_reentry_until": end + timedelta(hours=max(self.product_ids.mapped("step_nursery_reentry_hours"))),
            "step_nursery_withholding_until": end + timedelta(days=max(self.product_ids.mapped("step_nursery_restrictive_days"))),
        })
        return True


class NurseryFoliarProduct(models.Model):
    _inherit = "step.agriculture.application.product"

    step_nursery_product_id = fields.Many2one("product.product", string="Producto BPA", ondelete="restrict")
    step_nursery_lot_id = fields.Many2one("stock.lot", string="Lote insumo", ondelete="restrict")
    step_nursery_uom_id = fields.Many2one(related="step_nursery_product_id.uom_id", string="UdM")
    step_nursery_tracking = fields.Selection(related="step_nursery_product_id.tracking")
    step_nursery_actual_qty = fields.Float(string="Cantidad aplicada real", digits=(16, 6))
    step_nursery_source_id = fields.Many2one("stock.location", string="Origen del insumo", ondelete="restrict")
    step_nursery_use_dose = fields.Boolean(string="Usar dosis", copy=False,
        help="Confirme solo si aplicó el total calculado. Desmarque para indicar el consumo medido.")
    step_nursery_dose_qty = fields.Float(string="Total según dosis", digits=(16, 6), compute="_compute_nursery_spray")
    step_nursery_per_thousand = fields.Float(string="Insumo por 1.000 bandejas", digits=(16, 6), compute="_compute_nursery_spray")
    step_nursery_ingredient_id = fields.Many2one("step.agriculture.active.ingredient", string="Sustancia activa aplicada", readonly=True, ondelete="restrict")
    step_nursery_aptitude_id = fields.Many2one("step.agriculture.pesticide.aptitude", string="Aptitud aplicada", readonly=True, ondelete="restrict")
    step_nursery_reentry_hours = fields.Float(string="Reingreso (h)", readonly=True)
    step_nursery_label_days = fields.Integer(string="Carencia etiqueta (días)", readonly=True)
    step_nursery_us_days = fields.Integer(string="Carencia EEUU (días)", readonly=True)
    step_nursery_eu_days = fields.Integer(string="Carencia UE (días)", readonly=True)
    step_nursery_restrictive_days = fields.Integer(string="Carencia más restrictiva (días)", readonly=True)

    def _nursery_spray_quantity(self):
        self.ensure_one()
        if not self.step_nursery_use_dose or self.application_id.state != "status1":
            return self.step_nursery_actual_qty
        total = self.dosis_100_lts * self.application_id.step_nursery_water_liters / 100
        return total

    @api.depends("dosis_100_lts", "application_id.step_nursery_water_liters", "application_id.state",
                 "step_nursery_use_dose", "step_nursery_actual_qty", "step_nursery_uom_id.rounding",
                 "application_id.step_nursery_sprayed_trays")
    def _compute_nursery_spray(self):
        for line in self:
            app = line.application_id
            trays = app.step_nursery_sprayed_trays
            line.step_nursery_dose_qty = line.dosis_100_lts * app.step_nursery_water_liters / 100
            line.step_nursery_per_thousand = line._nursery_spray_quantity() * 1000 / trays if trays > 0 else 0

    def _check_nursery_foliar_product(self):
        for line in self.filtered(lambda row: row.application_id.step_nursery_foliar):
            product = line.step_nursery_product_id
            company = line.application_id.company_id
            source = line.step_nursery_source_id
            if source:
                source.check_access("read")
                if (not source.active or source.usage != "internal" or source.company_id != company
                        or not product.is_storable or product.categ_id.step_nursery_consigned_seed):
                    raise ValidationError(_("Seleccione una ubicación interna y un insumo propio con inventario."))
            quantity = line._nursery_spray_quantity()
            if (not product or not product.active or not product.is_bpa or product.type != "consu"
                    or product.categ_id.step_nursery_consigned_seed
                    or (product.company_id and product.company_id != company)
                    or not all(isfinite(value) and value > 0 for value in (line.dosis_100_lts, quantity))
                    or float_compare(quantity, 0, precision_rounding=product.uom_id.rounding) <= 0):
                raise ValidationError(_("Seleccione un producto BPA, dosis por 100 L y cantidad real positiva."))
            if abs(quantity - float_round(quantity, precision_rounding=product.uom_id.rounding)) > 1e-8:
                raise ValidationError(_("Revise la precisión del insumo o desmarque «Usar dosis» e indique la cantidad medida."))
            if ((product.tracking != "none") != bool(line.step_nursery_lot_id) or
                    (line.step_nursery_lot_id and (line.step_nursery_lot_id.product_id != product
                                                  or line.step_nursery_lot_id.company_id != company))):
                raise ValidationError(_("Seleccione el lote de insumo correspondiente."))

    def _check_nursery_product_edit(self, applications):
        applications._lock_nursery_foliar()
        if applications.filtered(lambda row: row.step_nursery_foliar and row.state != "status1"):
            raise ValidationError(_("Conserve el detalle de la aplicación registrada."))

    @api.model_create_multi
    def create(self, vals_list):
        applications = self.env["step.agriculture.application"].browse([vals["application_id"] for vals in vals_list if vals.get("application_id")])
        self._check_nursery_product_edit(applications)
        for vals in vals_list:
            if vals.get("step_nursery_product_id"):
                vals["producto_id"] = self.env["product.product"].browse(vals["step_nursery_product_id"]).product_tmpl_id.id
        return super().create(vals_list)

    def write(self, vals):
        if self.env.context.get("nursery_foliar_execution") is not _EXECUTING:
            self._check_nursery_product_edit(self.application_id | self.env["step.agriculture.application"].browse(vals.get("application_id", [])))
        if "step_nursery_product_id" in vals:
            vals["producto_id"] = self.env["product.product"].browse(vals["step_nursery_product_id"]).product_tmpl_id.id
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_nursery_foliar_product(self):
        self._check_nursery_product_edit(self.application_id)


class StockMove(models.Model):
    _inherit = "stock.move"

    step_nursery_foliar_id = fields.Many2one("step.agriculture.application", string="Aplicación fitosanitaria", ondelete="restrict", index=True, copy=False)


class NurseryLocation(models.Model):
    _inherit = "stock.location"

    step_nursery_foliar_ids = fields.One2many("step.agriculture.application", "step_nursery_bench_id")

    @api.depends("step_nursery_irrigation_water_ids.irrigation_id.step_nursery_reentry_until",
                 "step_nursery_foliar_ids.step_nursery_reentry_until", "step_nursery_foliar_ids.state")
    def _compute_nursery_reentry(self):
        super()._compute_nursery_reentry()
        for location in self:
            applications = location.step_nursery_foliar_ids.filtered(lambda row: row.step_nursery_foliar and row.state in _EXECUTED)
            location.step_nursery_reentry_until = max(filter(None, [location.step_nursery_reentry_until, *applications.mapped("step_nursery_reentry_until")]), default=False)


class NurseryProduction(models.Model):
    _inherit = "mrp.production"

    @api.depends("workorder_ids.step_nursery_irrigation_line_ids.irrigation_id.step_nursery_withholding_until",
                 "workorder_ids.step_nursery_foliar_ids.step_nursery_withholding_until", "workorder_ids.step_nursery_foliar_ids.state")
    def _compute_nursery_withholding(self):
        super()._compute_nursery_withholding()
        for production in self:
            applications = production.workorder_ids.step_nursery_foliar_ids.filtered(lambda row: row.step_nursery_foliar and row.state in _EXECUTED)
            production.step_nursery_withholding_until = max(filter(None, [production.step_nursery_withholding_until, *applications.mapped("step_nursery_withholding_until")]), default=False)


class StockPicking(models.Model):
    _inherit = "stock.picking"

    def _action_done(self):
        for picking in self.filtered(lambda record: record.picking_type_code == "outgoing"):
            lots = picking.move_line_ids.filtered("quantity").lot_id
            if lots:
                application = self.env["step.agriculture.application"].sudo().search([
                    ("step_nursery_foliar", "=", True), ("company_id", "=", picking.company_id.id),
                    ("step_nursery_production_id.lot_producing_id", "in", lots.ids), ("state", "in", _EXECUTED),
                    ("step_nursery_withholding_until", ">", fields.Datetime.now()),
                ], limit=1)
                if application:
                    raise UserError(_("El lote de la MO %s está en carencia hasta %s según la aplicación registrada.") % (
                        application.step_nursery_production_id.display_name, application.step_nursery_withholding_until))
        return super()._action_done()
