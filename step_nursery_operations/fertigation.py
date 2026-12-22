from collections import defaultdict
from datetime import timedelta
from math import isfinite

from odoo import _, api, Command, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tools import float_compare, float_round


_EXECUTE = object()


class IrrigationSector(models.Model):
    _inherit = "step.agriculture.irrigation.sector"

    step_nursery_greenhouse_id = fields.Many2one(
        "stock.location", string="Invernadero", check_company=True, ondelete="restrict",
    )
    step_nursery_bench_ids = fields.One2many(
        "stock.location", "step_nursery_irrigation_sector_id", string="Ubicaciones",
    )

    @api.constrains("step_nursery_greenhouse_id", "company_id")
    def _check_nursery_greenhouse(self):
        for sector in self:
            if sector.step_nursery_bench_ids - sector.step_nursery_greenhouse_id._nursery_sector_children():
                raise ValidationError(_("Las ubicaciones del sector deben pertenecer al invernadero seleccionado."))


class StockLocation(models.Model):
    _inherit = "stock.location"

    step_nursery_irrigation_sector_id = fields.Many2one(
        "step.agriculture.irrigation.sector", string="Sector de riego", check_company=True, ondelete="restrict",
    )
    step_nursery_irrigation_valve_id = fields.Many2one("step.agriculture.irrigation.valve", string="Válvula de riego", ondelete="restrict")
    step_nursery_irrigation_water_ids = fields.One2many("step.agriculture.irrigation.water", "step_nursery_bench_id")
    step_nursery_reentry_until = fields.Datetime(string="Reingreso permitido desde", compute="_compute_nursery_reentry")

    @api.depends("step_nursery_irrigation_water_ids.irrigation_id.step_nursery_reentry_until")
    def _compute_nursery_reentry(self):
        for location in self:
            applications = location.step_nursery_irrigation_water_ids.irrigation_id.filtered(lambda row: row.state in ("status2", "status3"))
            location.step_nursery_reentry_until = max(filter(None, applications.mapped("step_nursery_reentry_until")), default=False)

    @api.constrains("step_nursery_irrigation_sector_id", "step_nursery_irrigation_valve_id", "location_id", "company_id", "usage")
    def _check_nursery_irrigation_sector(self):
        for bench in self.filtered("step_nursery_irrigation_sector_id"):
            sector = bench.step_nursery_irrigation_sector_id
            if (sector.company_id != bench.company_id or not sector.step_nursery_greenhouse_id
                    or bench not in sector.step_nursery_greenhouse_id._nursery_sector_children()):
                raise ValidationError(_("Seleccione un sector del mismo invernadero y empresa que la ubicación."))
        for bench in self.filtered("step_nursery_irrigation_valve_id"):
            if bench.step_nursery_irrigation_valve_id.sector_id != bench.step_nursery_irrigation_sector_id:
                raise ValidationError(_("La válvula debe pertenecer al sector de riego de la ubicación."))


class NurseryEquipment(models.Model):
    _inherit = "maintenance.equipment"

    step_nursery_irrigation_equipment = fields.Boolean(string="Equipo de riego")


class NurseryOperation(models.Model):
    _inherit = "mrp.routing.workcenter"

    step_nursery_fertigation_stage = fields.Boolean(string="Etapa de riego y fertilización")


class NurseryProduction(models.Model):
    _inherit = "mrp.production"

    step_nursery_withholding_until = fields.Datetime(string="Carencia hasta", compute="_compute_nursery_withholding")

    @api.depends("workorder_ids.step_nursery_irrigation_line_ids.irrigation_id.step_nursery_withholding_until")
    def _compute_nursery_withholding(self):
        for production in self:
            applications = production.workorder_ids.step_nursery_irrigation_line_ids.irrigation_id.filtered(lambda row: row.state in ("status2", "status3"))
            production.step_nursery_withholding_until = max(filter(None, applications.mapped("step_nursery_withholding_until")), default=False)


class NurseryWorkorder(models.Model):
    _inherit = "mrp.workorder"

    step_nursery_fertigation_stage = fields.Boolean(related="operation_id.step_nursery_fertigation_stage", store=True)
    step_nursery_irrigation_line_ids = fields.One2many(
        "step.agriculture.irrigation.water", "step_nursery_workorder_id", string="Riego y fertilización",
    )
    step_nursery_irrigation_liters = fields.Float(string="Litros aplicados", compute="_compute_nursery_irrigation")
    step_nursery_irrigation_event_ids = fields.One2many("step.nursery.event", "workorder_id", string="Maquinaria de fertirriego",
        domain=[("step_nursery_irrigation_water_id", "!=", False), ("kind", "=", "watering")])

    @api.depends("step_nursery_irrigation_line_ids.litros_de_agua", "step_nursery_irrigation_line_ids.irrigation_id.state")
    def _compute_nursery_irrigation(self):
        for order in self:
            order.step_nursery_irrigation_liters = sum(order.step_nursery_irrigation_line_ids.filtered(
                lambda line: line.irrigation_id.state in ("status2", "status3")).mapped("litros_de_agua"))

    def _nursery_register_bpa_material(self, product, lot, quantity, source_values, *, source=None, component=None):
        self.ensure_one()
        order = self
        production = order.production_id
        values = production._get_move_raw_values(product, quantity, product.uom_id, operation_id=order.operation_id.id)
        values.update({"workorder_id": order.id, "manual_consumption": True, **source_values})
        if source:
            values["location_id"] = source.id
        # The BPA document is the source of actual consumption on the OT. A
        # planned component is decreased so it cannot be charged a second time.
        remaining = quantity
        pending = order._step_offline_components().filtered(lambda move: move.product_id == product
            and not move._step_seed_custody() and not move.step_nursery_irrigation_id and not move.step_nursery_foliar_id)
        if component:
            if component not in pending:
                raise ValidationError(_("Seleccione un componente pendiente de la OT sin otra aplicación."))
            pending = component | (pending - component)
        for move in pending:
            move.check_access("write")
            self.env.cr.execute("SELECT id FROM stock_move WHERE id=%s FOR UPDATE", (move.id,))
            move.invalidate_recordset()
            if (move.picked or move.state in ("done", "cancel") or move.product_id != product
                    or move.workorder_id != order or move.raw_material_production_id != production):
                raise ValidationError(_("Revise los componentes pendientes de la orden."))
            requested = product.uom_id._compute_quantity(remaining, move.product_uom, round=False)
            reduction = min(move.product_uom_qty, requested)
            if abs(float_round(reduction, precision_rounding=move.product_uom.rounding) - reduction) > 1e-8:
                raise ValidationError(_("La unidad del componente no permite registrar la cantidad exacta."))
            move._do_unreserve()
            move.product_uom_qty -= reduction
            remaining -= move.product_uom._compute_quantity(reduction, product.uom_id, round=False)
            if float_compare(remaining, 0, precision_rounding=product.uom_id.rounding) <= 0:
                break
        native = self.env["stock.move"].create(values)
        native._action_confirm(merge=False)
        if source or product.tracking != "none" or product.is_storable:
            native._do_unreserve()
            native._nursery_reserve_source(quantity, source or production.location_src_id, lot,
                                           exact=bool(source or product.tracking != "none"))
        else:
            native.quantity = quantity
        native.picked = True
        return native

    def _nursery_allocation_share(self, line):
        run = line.allocation_id.run_id
        if not line.allocation_id.step_nursery_fertigation_allocation:
            return super()._nursery_allocation_share(line)
        water = run._nursery_fertigation_water().filtered(lambda row: row.cost_center_id == line.allocation_id.center_id
            and row.step_nursery_production_id == self.production_id)
        weights = defaultdict(float)
        for row in water:
            weights[row.step_nursery_workorder_id.id] += row.litros_de_agua
        total = sum(weights.values())
        if not total or self.id not in weights:
            return 0
        before = sum(weight for order_id, weight in weights.items() if order_id < self.id)
        currency = self.company_id.currency_id
        return currency.round(line.amount * (before + weights[self.id]) / total) - currency.round(line.amount * before / total)


class IrrigationRecipe(models.Model):
    _inherit = "step.agriculture.irrigation.recipe"

    step_nursery_recipe = fields.Boolean(string="Receta de vivero", default=False)
    step_nursery_company_id = fields.Many2one("res.company", string="Empresa", default=lambda self: self.env.company)
    step_nursery_species_id = fields.Many2one("step.especie", string="Especie", ondelete="restrict")


class IrrigationRecipeLine(models.Model):
    _inherit = "step.agriculture.irrigation.recipe.line"

    step_nursery_dose_1000 = fields.Float(string="Dosis por 1.000 L", digits=(16, 6))
    step_nursery_product_id = fields.Many2one("product.product", string="Producto", ondelete="restrict")
    step_nursery_uom_id = fields.Many2one(related="step_nursery_product_id.uom_id", string="UdM")

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get("step_nursery_product_id"):
                vals["producto_id"] = self.env["product.product"].browse(vals["step_nursery_product_id"]).product_tmpl_id.id
        return super().create(vals_list)

    def write(self, vals):
        if "step_nursery_product_id" in vals:
            vals["producto_id"] = self.env["product.product"].browse(vals["step_nursery_product_id"]).product_tmpl_id.id
        return super().write(vals)

    @api.constrains("step_nursery_product_id", "step_nursery_dose_1000", "recipe_id")
    def _check_nursery_recipe_line(self):
        for line in self.filtered(lambda row: row.recipe_id.step_nursery_recipe):
            product = line.step_nursery_product_id
            if (not product or not product.is_bpa or product.type != "consu" or not product.active
                    or (product.company_id and product.company_id != line.recipe_id.step_nursery_company_id)
                    or not isfinite(line.step_nursery_dose_1000) or line.step_nursery_dose_1000 <= 0):
                raise ValidationError(_("La receta requiere productos BPA y dosis positivas por 1.000 litros."))


class Irrigation(models.Model):
    _inherit = "step.agriculture.irrigation"

    step_nursery_fertigation = fields.Boolean(string="Fertirriego de vivero", copy=False)
    step_nursery_recipe_id = fields.Many2one("step.agriculture.irrigation.recipe", string="Receta de fertilización",
                                            ondelete="restrict")
    step_nursery_equipment_id = fields.Many2one("maintenance.equipment", string="Equipo de riego",
                                               check_company=True, ondelete="restrict")
    step_nursery_equipment_hours = fields.Float(string="Horas de equipo", digits=(16, 4))
    step_nursery_parent_cost_id = fields.Many2one("account.analytic.account", string="Supra centro de costo",
                                                 check_company=True, ondelete="restrict")
    step_nursery_applied_at = fields.Datetime(string="Fecha y hora de aplicación", default=fields.Datetime.now)
    step_nursery_liters = fields.Float(string="Litros totales", compute="_compute_nursery_liters", store=True)
    step_nursery_workorder_ids = fields.Many2many("mrp.workorder", compute="_compute_nursery_liters", string="Órdenes de trabajo")
    step_nursery_reentry_until = fields.Datetime(string="Reingreso permitido desde", readonly=True, copy=False)
    step_nursery_withholding_until = fields.Datetime(string="Carencia hasta", readonly=True, copy=False)
    step_nursery_material_move_ids = fields.One2many("stock.move", "step_nursery_irrigation_id", string="Consumo en las OT")

    @api.depends("water_ids.litros_de_agua", "water_ids.step_nursery_workorder_id")
    def _compute_nursery_liters(self):
        for irrigation in self:
            irrigation.step_nursery_liters = sum(irrigation.water_ids.mapped("litros_de_agua"))
            irrigation.step_nursery_workorder_ids = irrigation.water_ids.step_nursery_workorder_id

    @api.onchange("step_nursery_recipe_id")
    def _onchange_nursery_recipe(self):
        if self.step_nursery_recipe_id:
            self.product_ids = [Command.clear()] + [Command.create({
                "step_nursery_product_id": line.step_nursery_product_id.id,
                "producto_id": line.step_nursery_product_id.product_tmpl_id.id,
                "dosis_x_1000_lt": line.step_nursery_dose_1000,
            }) for line in self.step_nursery_recipe_id.line_ids]
            self.slo_riego = False

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get("step_nursery_fertigation", self.env.context.get("default_step_nursery_fertigation")):
                if vals.get("state", "status1") != "status1" or vals.get("step_nursery_material_move_ids"):
                    raise ValidationError(_("Cree el fertirriego en estado ingresado y utilice la acción de ejecución."))
        return super().create(vals_list)

    def write(self, vals):
        nursery = self.filtered("step_nursery_fertigation")
        if self.env.context.get("nursery_fertigation_execution") is not _EXECUTE and nursery:
            if (set(vals) & {"state", "step_nursery_fertigation", "step_nursery_reentry_until",
                              "step_nursery_withholding_until", "step_nursery_material_move_ids"}
                    or (nursery.filtered(lambda row: row.state != "status1") and set(vals) - {"notes", "message_follower_ids"})):
                raise ValidationError(_("El fertirriego ejecutado conserva el registro de sus insumos y ubicaciones."))
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_nursery_irrigation(self):
        if self.filtered(lambda row: row.step_nursery_fertigation and row.state != "status1"):
            raise ValidationError(_("Conserve el fertirriego ejecutado para la trazabilidad."))

    def _nursery_application_date(self):
        self.ensure_one()
        timezone = self.company_id.resource_calendar_id.tz or "America/Santiago"
        return fields.Date.context_today(self.with_context(tz=timezone), timestamp=self.step_nursery_applied_at)

    def _check_nursery_irrigation_ready(self):
        self.ensure_one()
        if (not self.step_nursery_fertigation or self.state != "status1" or not self.water_ids
                or not self.step_nursery_applied_at or self.step_nursery_applied_at > fields.Datetime.now() or not isfinite(self.step_nursery_liters)
                or self.step_nursery_liters <= 0):
            raise ValidationError(_("Indique fecha, ubicaciones y litros de riego antes de ejecutar."))
        tank = self.estanque_riego_id
        if tank and (tank.company_id != self.company_id or not tank.is_bpa or
                     any(line.step_nursery_tank_id != tank for line in self.product_ids)):
            raise ValidationError(_("Revise los orígenes de los insumos. Si usa varios estanques, deje vacío el estanque general."))
        if self.step_nursery_equipment_id and not self.step_nursery_equipment_id.step_nursery_irrigation_equipment:
            raise ValidationError(_("Seleccione un equipo identificado como equipo de riego."))
        if (not isfinite(self.step_nursery_equipment_hours) or self.step_nursery_equipment_hours < 0
                or bool(self.step_nursery_equipment_hours) != bool(self.step_nursery_equipment_id)):
            raise ValidationError(_("Indique equipo de riego y sus horas reales de uso."))
        if self.slo_riego and self.product_ids or not self.slo_riego and not self.product_ids:
            raise ValidationError(_("Seleccione sólo riego o indique los productos de fertilización."))
        recipe = self.step_nursery_recipe_id
        if recipe and (not recipe.step_nursery_recipe or recipe.step_nursery_company_id != self.company_id):
            raise ValidationError(_("Seleccione una receta de fertilización de la empresa."))
        for water in self.water_ids:
            water._check_nursery_water()
            water.step_nursery_workorder_id._check_nursery_component_open()
            if recipe.step_nursery_species_id and water.step_nursery_workorder_id.production_id.step_nursery_plan_ids.cycle_id.species_id != recipe.step_nursery_species_id:
                raise ValidationError(_("La especie de la receta debe coincidir con la orden de fabricación."))
        self.product_ids._check_nursery_product()
        self.water_ids._check_field_book_details()
        if self.step_nursery_recommended_by_id and self.step_nursery_recommended_by_id.company_id != self.company_id:
            raise ValidationError(_("Seleccione un responsable de la misma empresa."))
        if self.step_nursery_recommended_on and self.step_nursery_recommended_on > self._nursery_application_date():
            raise ValidationError(_("La recomendación debe ser anterior o igual a la aplicación."))
        if self.step_nursery_parent_cost_id:
            applied_date = self._nursery_application_date()
            week = applied_date - timedelta(days=applied_date.weekday())
            if self.env["step.nursery.cost.run"].sudo().search_count([
                ("parent_id", "=", self.step_nursery_parent_cost_id.id), ("week_start", "=", week), ("state", "=", "done"),
            ], limit=1):
                raise ValidationError(_("El reparto de esta semana ya está confirmado. Solicite a Contabilidad revertirlo antes de añadir aplicaciones."))

    def action_nursery_execute_irrigation(self):
        self.ensure_one()
        if not self.env.user.has_group("step_nursery_operations.group_nursery_operator") and not self.env.su:
            raise AccessError(_("El registro de fertirriego requiere permiso de Operación de vivero."))
        self.check_access("write")
        self.env.cr.execute("SELECT id FROM step_agriculture_irrigation WHERE id=%s FOR UPDATE", (self.id,))
        self.invalidate_recordset()
        if self.step_nursery_fertigation and self.state in ("status2", "status3"):
            return True
        if self.step_nursery_parent_cost_id:
            self.env.cr.execute("SELECT id FROM account_analytic_account WHERE id=%s FOR UPDATE", (self.step_nursery_parent_cost_id.id,))
        orders = self.water_ids.step_nursery_workorder_id
        if orders:
            self.env.cr.execute("SELECT id FROM mrp_production WHERE id IN %s ORDER BY id FOR UPDATE", (tuple(orders.production_id.ids),))
            self.env.cr.execute("SELECT id FROM mrp_workorder WHERE id IN %s ORDER BY id FOR UPDATE", (tuple(orders.ids),))
            orders.invalidate_recordset()
            orders.production_id.invalidate_recordset()
        self._check_nursery_irrigation_ready()
        event_model = self.env["step.nursery.event"].with_context(nursery_fertigation_execution=_EXECUTE)
        liters_uom = self.env.ref("uom.product_uom_litre")
        liters_by_order = defaultdict(float)
        previous_liters = 0.0
        for water in self.water_ids:
            order = water.step_nursery_workorder_id
            water.write({"step_nursery_sector_snapshot_id": water.step_nursery_sector_id.id,
                         "vlvula_id": water.step_nursery_bench_id.step_nursery_irrigation_valve_id.id})
            liters_by_order[order] += water.litros_de_agua
            before_hours = float_round(self.step_nursery_equipment_hours * previous_liters / self.step_nursery_liters, precision_digits=2)
            previous_liters += water.litros_de_agua
            after_hours = float_round(self.step_nursery_equipment_hours * previous_liters / self.step_nursery_liters, precision_digits=2)
            event_model.create({
                "kind": "watering", "production_id": order.production_id.id, "workorder_id": order.id,
                "bench_id": water.step_nursery_bench_id.id, "performed_at": self.step_nursery_applied_at,
                "quantity": water.litros_de_agua, "uom_id": liters_uom.id,
                "step_nursery_irrigation_water_id": water.id,
                "step_nursery_equipment_id": self.step_nursery_equipment_id.id,
                "step_nursery_output_hours": after_hours - before_hours,
            })
        for line in self.product_ids:
            product = line.step_nursery_product_id
            total = line.step_nursery_total
            if float_compare(total, 0, precision_rounding=product.uom_id.rounding) <= 0:
                raise ValidationError(_("La dosis total de %s es inferior a la precisión de su unidad de medida.") % product.display_name)
            line.with_context(nursery_fertigation_execution=_EXECUTE).write({
                "producto_id": product.product_tmpl_id.id, "cantidad_producto": total, "litros_mezcla": self.step_nursery_liters,
                "dosis_x_1000_lt": line.step_nursery_effective_dose,
                "step_nursery_ingredient_id": product.agriculture_active_ingredient_id.id,
                "step_nursery_aptitude_id": product.registration_aptitude_id.id,
            })
            previous = 0.0
            for order, liters in sorted(liters_by_order.items(), key=lambda pair: pair[0].id):
                before = float_round(total * previous / self.step_nursery_liters, precision_rounding=product.uom_id.rounding)
                previous += liters
                quantity = float_round(total * previous / self.step_nursery_liters, precision_rounding=product.uom_id.rounding) - before
                if quantity > 0:
                    self._register_nursery_material(order, line, quantity)
            for water in self.water_ids:
                event_model.create({
                    "kind": "fertilizing", "production_id": water.step_nursery_workorder_id.production_id.id,
                    "workorder_id": water.step_nursery_workorder_id.id, "bench_id": water.step_nursery_bench_id.id,
                    "performed_at": self.step_nursery_applied_at, "material_id": product.id,
                    "quantity": total * water.litros_de_agua / self.step_nursery_liters, "uom_id": product.uom_id.id,
                    "step_nursery_irrigation_water_id": water.id,
                })
        products = self.product_ids.step_nursery_product_id
        applied = self.step_nursery_applied_at
        self.with_context(nursery_fertigation_execution=_EXECUTE).write({
            "state": "status2", "fecha_aplicacin": self._nursery_application_date(), "litros_mezcla": self.step_nursery_liters,
            "tipo_mezcla": "Sólo riego" if self.slo_riego else "Riego y fertilización",
            "step_nursery_reentry_until": applied + timedelta(hours=max(products.mapped("hrs_reingreso"), default=0)),
            "step_nursery_withholding_until": applied + timedelta(days=max(products.mapped("dia_carencia"), default=0)),
        })
        return True

    def _register_nursery_material(self, order, line, quantity):
        product = line.step_nursery_product_id
        order._nursery_register_bpa_material(
            product, line.step_nursery_lot_id, quantity, {"step_nursery_irrigation_id": self.id},
            source=line.step_nursery_source_id,
        )

class IrrigationWater(models.Model):
    _inherit = "step.agriculture.irrigation.water"

    step_nursery_bench_id = fields.Many2one("stock.location", string="Ubicación", ondelete="restrict")
    step_nursery_sector_id = fields.Many2one(related="step_nursery_bench_id.step_nursery_irrigation_sector_id", string="Sector de riego")
    step_nursery_sector_snapshot_id = fields.Many2one("step.agriculture.irrigation.sector", string="Sector aplicado", readonly=True, ondelete="restrict", copy=False)
    step_nursery_workorder_id = fields.Many2one("mrp.workorder", string="OT de fertirriego", ondelete="restrict")
    step_nursery_production_id = fields.Many2one(related="step_nursery_workorder_id.production_id", string="MO", store=True)
    step_nursery_available_order_ids = fields.Many2many("mrp.workorder", compute="_compute_nursery_orders")
    step_nursery_share = fields.Float(string="Participación (%)", compute="_compute_nursery_share")

    @api.depends("step_nursery_bench_id", "irrigation_id.company_id")
    def _compute_nursery_orders(self):
        for water in self:
            water.step_nursery_available_order_ids = self.env["mrp.workorder"].search([
                ("company_id", "=", water.irrigation_id.company_id.id), ("step_nursery_fertigation_stage", "=", True),
                ("production_id.state", "in", ["confirmed", "progress", "to_close"]),
                ("state", "not in", ["done", "cancel"]), "|",
                ("production_id.step_nursery_plan_ids.bench_id", "=", water.step_nursery_bench_id.id),
                ("production_id.step_nursery_plan_ids.slot_ids.bench_id", "=", water.step_nursery_bench_id.id),
            ]) if water.step_nursery_bench_id else False

    @api.depends("litros_de_agua", "irrigation_id.step_nursery_liters")
    def _compute_nursery_share(self):
        for water in self:
            total = water.irrigation_id.step_nursery_liters
            water.step_nursery_share = 100 * water.litros_de_agua / total if total else 0

    @api.onchange("step_nursery_workorder_id")
    def _onchange_nursery_order(self):
        self.cost_center_id = self.step_nursery_workorder_id.workcenter_id.step_nursery_cost_center_id

    @api.constrains("step_nursery_bench_id", "step_nursery_workorder_id", "litros_de_agua", "cost_center_id")
    def _check_nursery_water(self):
        for water in self.filtered(lambda row: row.irrigation_id.step_nursery_fertigation):
            irrigation = water.irrigation_id
            bench = water.step_nursery_bench_id
            order = water.step_nursery_workorder_id
            if (not bench.step_nursery_irrigation_sector_id or bench.company_id != irrigation.company_id
                    or order not in water.step_nursery_available_order_ids or not isfinite(water.litros_de_agua)
                    or water.litros_de_agua <= 0):
                raise ValidationError(_("Indique litros positivos, una ubicación con sector de riego y su OT abierta."))
            parent = irrigation.step_nursery_parent_cost_id
            if parent and (not parent.step_cost_pool or water.cost_center_id.step_cost_parent_id != parent):
                raise ValidationError(_("El centro de la ubicación debe depender del supra centro seleccionado."))

    def write(self, vals):
        if self.filtered(lambda row: row.irrigation_id.step_nursery_fertigation and row.irrigation_id.state != "status1"):
            raise ValidationError(_("El riego ejecutado conserva sus cantidades y destinos."))
        return super().write(vals)

    @api.model_create_multi
    def create(self, vals_list):
        irrigations = self.env["step.agriculture.irrigation"].browse([vals.get("irrigation_id") for vals in vals_list if vals.get("irrigation_id")])
        if irrigations.filtered(lambda row: row.step_nursery_fertigation and row.state != "status1"):
            raise ValidationError(_("No se pueden añadir ubicaciones a un fertirriego ejecutado."))
        return super().create(vals_list)

    @api.ondelete(at_uninstall=False)
    def _unlink_nursery_water(self):
        if self.filtered(lambda row: row.irrigation_id.step_nursery_fertigation and row.irrigation_id.state != "status1"):
            raise ValidationError(_("Conserve el detalle de riego ejecutado."))


class IrrigationProduct(models.Model):
    _inherit = "step.agriculture.irrigation.product"

    step_nursery_product_id = fields.Many2one("product.product", string="Producto BPA", ondelete="restrict")
    step_nursery_uom_id = fields.Many2one(related="step_nursery_product_id.uom_id", string="UdM")
    step_nursery_lot_id = fields.Many2one("stock.lot", string="Lote del insumo", ondelete="restrict")
    step_nursery_tracking = fields.Selection(related="step_nursery_product_id.tracking")
    step_nursery_source_id = fields.Many2one(
        "stock.location", string="Ubicación de origen", ondelete="restrict",
        help="Seleccione la sala de riego si tiene stock propio. Si se deja vacío se usa el origen de la orden de fabricación.",
    )
    step_nursery_tank_id = fields.Many2one(related="step_nursery_source_id.step_nursery_tank_id", string="Estanque")
    step_nursery_by_quantity = fields.Boolean(
        string="Por cantidad real", copy=False, help="Use el total medido en esta aplicación cuando la dosificación varía.",
    )
    step_nursery_measured_qty = fields.Float(string="Cantidad medida", digits=(16, 6), copy=False)
    step_nursery_effective_dose = fields.Float(
        string="Dosis efectiva por 1.000 L", compute="_compute_nursery_total", digits=(16, 6),
    )
    step_nursery_total = fields.Float(string="Total de producto", compute="_compute_nursery_total", digits=(16, 6))

    @api.depends("dosis_x_1000_lt", "irrigation_id.step_nursery_liters",
                 "step_nursery_by_quantity", "step_nursery_measured_qty")
    def _compute_nursery_total(self):
        for line in self:
            liters = line.irrigation_id.step_nursery_liters
            if line.step_nursery_by_quantity:
                line.step_nursery_total = line.step_nursery_measured_qty
                line.step_nursery_effective_dose = line.step_nursery_measured_qty * 1000 / liters if liters else 0
            else:
                line.step_nursery_total = line.dosis_x_1000_lt * liters / 1000
                line.step_nursery_effective_dose = line.dosis_x_1000_lt

    @api.constrains("step_nursery_product_id", "step_nursery_lot_id", "dosis_x_1000_lt",
                    "step_nursery_source_id", "step_nursery_by_quantity", "step_nursery_measured_qty")
    def _check_nursery_product(self):
        for line in self.filtered(lambda row: row.irrigation_id.step_nursery_fertigation):
            product = line.step_nursery_product_id
            source = line.step_nursery_source_id
            value = line.step_nursery_measured_qty if line.step_nursery_by_quantity else line.dosis_x_1000_lt
            if (not product or not product.active or not product.is_bpa or product.type != "consu"
                    or product.categ_id.step_nursery_consigned_seed
                    or (product.company_id and product.company_id != line.irrigation_id.company_id)
                    or not isfinite(value) or value <= 0):
                raise ValidationError(_("Seleccione un producto BPA e indique una dosis o cantidad real positiva."))
            if line.step_nursery_by_quantity and abs(value - float_round(value, precision_rounding=product.uom_id.rounding)) > 1e-8:
                raise ValidationError(_("La cantidad medida debe respetar la precisión de la unidad de medida."))
            if source:
                source.check_access("read")
                if (not source.active or source.usage != "internal" or source.company_id != line.irrigation_id.company_id
                        or not product.is_storable):
                    raise ValidationError(_("Use un producto con inventario y una ubicación interna de la misma empresa."))
            if product.tracking == "none" and line.step_nursery_lot_id:
                raise ValidationError(_("Quite el lote del producto sin seguimiento."))
            if product.tracking != "none" and (line.step_nursery_lot_id.product_id != product
                    or line.step_nursery_lot_id.company_id != line.irrigation_id.company_id):
                raise ValidationError(_("Seleccione el lote del producto aplicado."))

    def write(self, vals):
        if self.filtered(lambda row: row.irrigation_id.step_nursery_fertigation and row.irrigation_id.state != "status1"):
            raise ValidationError(_("El fertirriego ejecutado conserva sus productos."))
        if "step_nursery_product_id" in vals:
            vals["producto_id"] = self.env["product.product"].browse(vals["step_nursery_product_id"]).product_tmpl_id.id
        return super().write(vals)

    @api.model_create_multi
    def create(self, vals_list):
        irrigations = self.env["step.agriculture.irrigation"].browse([vals.get("irrigation_id") for vals in vals_list if vals.get("irrigation_id")])
        if irrigations.filtered(lambda row: row.step_nursery_fertigation and row.state != "status1"):
            raise ValidationError(_("No se pueden añadir productos a un fertirriego ejecutado."))
        for vals in vals_list:
            if vals.get("step_nursery_product_id"):
                vals["producto_id"] = self.env["product.product"].browse(vals["step_nursery_product_id"]).product_tmpl_id.id
        return super().create(vals_list)

    @api.ondelete(at_uninstall=False)
    def _unlink_nursery_product(self):
        if self.filtered(lambda row: row.irrigation_id.step_nursery_fertigation and row.irrigation_id.state != "status1"):
            raise ValidationError(_("Conserve los productos del fertirriego ejecutado."))


class NurseryEvent(models.Model):
    _inherit = "step.nursery.event"

    step_nursery_irrigation_water_id = fields.Many2one("step.agriculture.irrigation.water", string="Registro de fertirriego",
                                                        ondelete="restrict", copy=False)

    @api.model_create_multi
    def create(self, vals_list):
        if self.env.context.get("nursery_fertigation_execution") is not _EXECUTE and any(vals.get("step_nursery_irrigation_water_id") for vals in vals_list):
            raise ValidationError(_("Registre la bitácora desde la aplicación de fertirriego."))
        return super().create(vals_list)

    def write(self, vals):
        if self.filtered("step_nursery_irrigation_water_id") or "step_nursery_irrigation_water_id" in vals:
            raise ValidationError(_("La bitácora del fertirriego ejecutado conserva los datos originales."))
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_nursery_irrigation_event(self):
        if self.filtered("step_nursery_irrigation_water_id"):
            raise ValidationError(_("Conserve la bitácora del fertirriego ejecutado."))


class StockMove(models.Model):
    _inherit = "stock.move"

    step_nursery_irrigation_id = fields.Many2one("step.agriculture.irrigation", string="Fertirriego", ondelete="restrict",
                                                  index=True, copy=False)


class AnalyticAccount(models.Model):
    _inherit = "account.analytic.account"

    step_nursery_fertigation_driver_id = fields.Many2one("step.sawmill.costing.driver", string="Driver de litros de fertirriego", ondelete="restrict")

    @api.constrains("step_nursery_fertigation_driver_id", "step_cost_pool", "company_id")
    def _check_nursery_fertigation_driver(self):
        for account in self.filtered("step_nursery_fertigation_driver_id"):
            driver = account.step_nursery_fertigation_driver_id
            if (not account.step_cost_pool or not driver.active or (driver.company_id and driver.company_id != account.company_id)
                    or driver.uom_id != self.env.ref("uom.product_uom_litre")):
                raise ValidationError(_("Configure el driver en litros de un supra centro de costo de la empresa."))


class CostRun(models.Model):
    _inherit = "step.nursery.cost.run"

    def _nursery_fertigation_water(self):
        self.ensure_one()
        return self.env["step.agriculture.irrigation.water"].search([
            ("irrigation_id.step_nursery_fertigation", "=", True),
            ("irrigation_id.state", "in", ["status2", "status3"]),
            ("irrigation_id.step_nursery_parent_cost_id", "=", self.parent_id.id),
            ("irrigation_id.fecha_aplicacin", ">=", self.week_start),
            ("irrigation_id.fecha_aplicacin", "<=", self.week_end),
        ])

    def _driver_weights(self, driver, children):
        if driver != self.parent_id.step_nursery_fertigation_driver_id:
            return super()._driver_weights(driver, children)
        weights = defaultdict(float)
        for line in self._nursery_fertigation_water():
            weights[line.cost_center_id.id] += line.litros_de_agua
        total = sum(weights.values())
        if not total or set(weights) - set(children.ids):
            raise UserError(_("Revise las aplicaciones y centros de costo del fertirriego de esta semana."))
        return [(child.id, weights[child.id]) for child in children if weights[child.id]], total

    def action_confirm(self):
        driver = self.parent_id.step_nursery_fertigation_driver_id
        if driver and self.line_ids.driver_id != driver:
            raise UserError(_("Utilice un supra centro exclusivo de fertirriego para repartir por litros hasta las OT."))
        result = super().action_confirm()
        if driver:
            water = self._nursery_fertigation_water()
            for center in self.line_ids.center_id:
                batches = defaultdict(float)
                for row in water.filtered(lambda record: record.cost_center_id == center):
                    batches[row.step_nursery_production_id.id] += row.litros_de_agua
                self.env["step.nursery.batch.allocation"].create({
                    "run_id": self.id, "center_id": center.id, "company_id": self.company_id.id,
                    "step_nursery_fertigation_allocation": True,
                    "line_ids": [Command.create({"production_id": production, "weight": liters}) for production, liters in batches.items()],
                })
        return result


class BatchAllocation(models.Model):
    _inherit = "step.nursery.batch.allocation"

    step_nursery_fertigation_allocation = fields.Boolean(string="Distribuido por litros de fertirriego", readonly=True, copy=False)


class StockPicking(models.Model):
    _inherit = "stock.picking"

    def _action_done(self):
        for picking in self.filtered(lambda record: record.picking_type_code == "outgoing"):
            lots = picking.move_line_ids.filtered("quantity").lot_id
            if lots:
                water = self.env["step.agriculture.irrigation.water"].sudo().search([
                    ("step_nursery_production_id.lot_producing_id", "in", lots.ids),
                    ("irrigation_id.company_id", "=", picking.company_id.id),
                    ("irrigation_id.step_nursery_fertigation", "=", True),
                    ("irrigation_id.state", "in", ["status2", "status3"]),
                    ("irrigation_id.step_nursery_withholding_until", ">", fields.Datetime.now()),
                ], limit=1)
                if water:
                    raise UserError(_("El lote de la MO %s está en carencia hasta %s según el fertirriego registrado.") % (
                        water.step_nursery_production_id.display_name, water.irrigation_id.step_nursery_withholding_until))
        return super()._action_done()
