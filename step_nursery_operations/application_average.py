from math import isfinite

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, ValidationError


def _application_costs(moves):
    """Use the originating application before a manual tag, never both."""
    irrigation = pump = 0.0
    unvalued = 0
    for move in moves:
        cost = move.step_nursery_actual_material_cost
        if move.step_nursery_material_cost_source != "valued" or not isfinite(cost) or cost <= 0:
            unvalued += 1
        elif move.step_nursery_irrigation_id or (
            not move.step_nursery_foliar_id and move.step_nursery_manual_method == "irrigation"
        ):
            irrigation += cost
        else:
            pump += cost
    return irrigation, pump, unvalued


class NurseryApplicationAverage(models.TransientModel):
    _name = "step.nursery.application.average"
    _description = "Costo de aplicaciones por temporada"
    _check_company_auto = True

    company_id = fields.Many2one("res.company", string="Empresa", default=lambda self: self.env.company,
                                 required=True, readonly=True)
    currency_id = fields.Many2one(related="company_id.currency_id", string="Moneda")
    source = fields.Selection([
        ("odoo", "Temporada en Odoo"), ("history", "Totales históricos manuales"),
    ], string="Origen de los datos", default="odoo", required=True)
    season_id = fields.Many2one("step.temporada", string="Temporada", check_company=True)
    historical_cost = fields.Monetary(string="Total histórico de aplicaciones")
    historical_plants = fields.Integer(string="Plantas buenas históricas")
    budget_plants = fields.Integer(string="Plantas a presupuestar")

    order_count = fields.Integer(string="Órdenes cerradas", compute="_compute_reference")
    open_count = fields.Integer(string="Órdenes abiertas excluidas", compute="_compute_reference")
    covered_count = fields.Integer(string="Con plantas verificadas", compute="_compute_reference")
    untreated_count = fields.Integer(string="Sin aplicaciones registradas", compute="_compute_reference")
    move_count = fields.Integer(string="Consumos registrados", compute="_compute_reference")
    unvalued_count = fields.Integer(string="Sin costo positivo verificado", compute="_compute_reference")
    irrigation_cost = fields.Monetary(string="Riego", compute="_compute_reference")
    pump_cost = fields.Monetary(string="Bomba y aplicaciones foliares", compute="_compute_reference")
    total_cost = fields.Monetary(string="Total de aplicaciones", compute="_compute_reference")
    good_plants = fields.Float(string="Plantas buenas verificadas", digits="Product Unit of Measure",
                               compute="_compute_reference")
    ready = fields.Boolean(compute="_compute_reference")
    cost_per_plant = fields.Float(string="Costo por planta", digits=(16, 6), compute="_compute_reference")
    estimate = fields.Monetary(string="Presupuesto estimado", compute="_compute_estimate")

    def _check_scope(self):
        self.ensure_one()
        if not self.env.user.has_group("step_nursery_operations.group_nursery_operator"):
            raise AccessError(_("Se requiere acceso a Operación de vivero."))
        if self.company_id != self.env.company:
            raise ValidationError(_("Abra la consulta en la empresa activa."))
        if self.source == "odoo" and self.season_id:
            self.season_id.check_access("read")
            if self.season_id.company_id and self.season_id.company_id != self.company_id:
                raise ValidationError(_("La temporada pertenece a otra empresa."))

    def _season_orders(self):
        self._check_scope()
        if self.source != "odoo" or not self.season_id:
            raise ValidationError(_("Seleccione una temporada de Odoo."))
        return self.env["mrp.production"].search([
            ("company_id", "=", self.company_id.id), ("state", "!=", "cancel"),
            ("step_nursery_plan_ids.cycle_id.season_id", "=", self.season_id.id),
        ])

    def _consumption_domain(self, closed):
        # One stock.move can carry a manual marker and an application reference.
        # A single search by raw-material origin also excludes internal transfers.
        return [
            ("company_id", "=", self.company_id.id), ("raw_material_production_id", "in", closed.ids),
            ("state", "=", "done"), ("quantity", ">", 0),
            ("location_id.usage", "=", "internal"), ("location_dest_id.usage", "=", "production"),
            "|", "|", ("step_nursery_irrigation_id", "!=", False), ("step_nursery_foliar_id", "!=", False),
            ("step_nursery_manual_method", "in", ["irrigation", "pump"]),
        ]

    def _season_values(self):
        orders = self._season_orders()
        closed = orders.filtered(lambda order: order.state == "done")
        moves = self.env["stock.move"].search(self._consumption_domain(closed))
        irrigation, pump, unvalued = _application_costs(moves)
        plants = 0.0
        covered = 0
        for order in closed:
            # The native cost basis requires a unique finished lot, a cycle in
            # plants (never trays), units and classified, deducted scrap.
            if order.step_nursery_plan_ids.cycle_id.season_id != self.season_id:
                continue
            useful = order.step_nursery_useful_plants
            if isfinite(useful) and useful > 0:
                covered += 1
                plants += useful
        return {
            "order_count": len(closed), "open_count": len(orders) - len(closed),
            "covered_count": covered, "untreated_count": len(closed - moves.raw_material_production_id),
            "move_count": len(moves), "unvalued_count": unvalued, "good_plants": plants,
            "irrigation_cost": irrigation, "pump_cost": pump, "total_cost": irrigation + pump,
            "ready": bool(moves) and not unvalued and covered == len(closed) and plants > 0,
        }

    @api.depends("company_id", "source", "season_id", "historical_cost", "historical_plants")
    @api.depends_context("company", "uid")
    def _compute_reference(self):
        for wizard in self:
            values = {}
            if wizard.source == "history":
                wizard._check_scope()
                cost, plants = wizard.historical_cost, wizard.historical_plants
                if not isfinite(cost) or cost < 0 or plants < 0:
                    raise ValidationError(_("Revise el monto y la cantidad de plantas del histórico."))
                values = {"total_cost": cost, "good_plants": plants, "ready": cost > 0 and plants > 0}
            elif wizard.season_id:
                values = wizard._season_values()
            wizard.order_count = values.get("order_count", 0)
            wizard.open_count = values.get("open_count", 0)
            wizard.covered_count = values.get("covered_count", 0)
            wizard.untreated_count = values.get("untreated_count", 0)
            wizard.move_count = values.get("move_count", 0)
            wizard.unvalued_count = values.get("unvalued_count", 0)
            wizard.irrigation_cost = values.get("irrigation_cost", 0)
            wizard.pump_cost = values.get("pump_cost", 0)
            wizard.total_cost = values.get("total_cost", 0)
            wizard.good_plants = values.get("good_plants", 0)
            wizard.ready = values.get("ready", False)
            wizard.cost_per_plant = wizard.total_cost / wizard.good_plants if wizard.ready else 0

    @api.depends("ready", "budget_plants", "total_cost", "good_plants", "currency_id")
    def _compute_estimate(self):
        for wizard in self:
            if wizard.budget_plants < 0:
                raise ValidationError(_("La cantidad a presupuestar no puede ser negativa."))
            # Round only the final amount. The displayed unit rate has six decimals.
            wizard.estimate = wizard.currency_id.round(
                wizard.total_cost * wizard.budget_plants / wizard.good_plants
            ) if wizard.ready else 0

    def action_open_consumption(self):
        self.ensure_one()
        self.check_access("read")
        closed = self._season_orders().filtered(lambda order: order.state == "done")
        action = self.env["ir.actions.actions"]._for_xml_id("step_nursery_operations.action_nursery_consumption")
        action["domain"] = self._consumption_domain(closed)
        return action

    def action_open_orders(self):
        self.ensure_one()
        self.check_access("read")
        closed = self._season_orders().filtered(lambda order: order.state == "done")
        action = self.env["ir.actions.actions"]._for_xml_id("step_nursery_operations.action_nursery_manufacturing")
        action.update(domain=[("id", "in", closed.ids)], context={"create": False})
        return action
