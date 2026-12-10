from odoo import api, fields, models


class MachineryCategory(models.Model):
    _inherit = "fleet.vehicle.model.category"

    step_cost_company_id = fields.Many2one(
        "res.company", string="Empresa", compute="_compute_cost_company")
    step_fuel_product_id = fields.Many2one(
        "product.template", string="Producto de combustible", company_dependent=True, check_company=True)
    step_fuel_liters_per_hour = fields.Float(string="Litros por hora máquina", company_dependent=True)
    step_fuel_unit_cost = fields.Float(string="Costo por litro", company_dependent=True)
    step_standard_monthly_hours = fields.Float(string="Horas estándar del mes", company_dependent=True)
    step_fuel_kilometers_per_liter = fields.Float(string="Kilómetros por litro", company_dependent=True)
    step_standard_monthly_kilometers = fields.Float(string="Kilómetros estándar por mes", company_dependent=True)
    step_cost_by_kilometer = fields.Boolean(compute="_compute_cost_by_kilometer")
    step_fuel_kilometer_cost = fields.Float(string="Costo combustible por kilómetro", compute="_compute_kilometer_cost")
    step_consumption_kilometer_cost = fields.Float(string="Costo mantención por kilómetro", compute="_compute_kilometer_cost")
    step_provision_kilometer_cost = fields.Float(string="Costo provisión por kilómetro", compute="_compute_kilometer_cost")
    step_standard_kilometer_cost = fields.Float(string="Costo estándar por kilómetro", compute="_compute_kilometer_cost")
    step_monthly_consumption_ids = fields.One2many(
        "step.machinery.category.cost.line", "category_id", string="Consumos mensuales",
        domain=lambda self: [("kind", "=", "consumption"), ("company_id", "=", self.env.company.id)],
        context={"default_kind": "consumption"}, depends_context=("company",),
    )
    step_monthly_provision_ids = fields.One2many(
        "step.machinery.category.cost.line", "category_id", string="Provisiones mensuales",
        domain=lambda self: [("kind", "=", "provision"), ("company_id", "=", self.env.company.id)],
        context={"default_kind": "provision"}, depends_context=("company",),
    )
    step_fuel_hour_cost = fields.Float(string="Costo combustible por hora", compute="_compute_hourly_cost")
    step_consumption_hour_cost = fields.Float(string="Costo mantención por hora", compute="_compute_hourly_cost")
    step_provision_hour_cost = fields.Float(string="Costo provisión por hora", compute="_compute_hourly_cost")
    step_standard_hour_cost = fields.Float(string="Costo estándar por hora máquina", compute="_compute_hourly_cost")

    @api.depends(lambda self: ("step_mining_vehicle_kind",) if "step_mining_vehicle_kind" in self._fields else ())
    def _compute_cost_by_kilometer(self):
        has_mining_classification = "step_mining_vehicle_kind" in self._fields
        for category in self:
            category.step_cost_by_kilometer = has_mining_classification and category.step_mining_vehicle_kind in (
                "truck", "pickup",
            )

    @api.depends_context("company")
    @api.depends("step_fuel_unit_cost", "step_fuel_kilometers_per_liter",
                 "step_monthly_consumption_ids.kilometer_amount", "step_monthly_provision_ids.kilometer_amount")
    def _compute_kilometer_cost(self):
        for category in self:
            efficiency = category.step_fuel_kilometers_per_liter
            fuel = category.step_fuel_unit_cost / efficiency if efficiency > 0 else 0
            consumption = sum(category.step_monthly_consumption_ids.mapped("kilometer_amount"))
            provision = sum(category.step_monthly_provision_ids.mapped("kilometer_amount"))
            category.step_fuel_kilometer_cost = fuel
            category.step_consumption_kilometer_cost = consumption
            category.step_provision_kilometer_cost = provision
            category.step_standard_kilometer_cost = fuel + consumption + provision

    @api.constrains("step_fuel_product_id")
    def _check_fuel_company(self):
        self._check_company(["step_fuel_product_id"])

    @api.depends_context("company")
    def _compute_cost_company(self):
        for category in self:
            category.step_cost_company_id = self.env.company

    @api.depends_context("company")
    @api.depends("step_fuel_liters_per_hour", "step_fuel_unit_cost", "step_standard_monthly_hours",
                 "step_monthly_consumption_ids.monthly_amount", "step_monthly_consumption_ids.hourly_amount",
                 "step_monthly_provision_ids.monthly_amount", "step_monthly_provision_ids.hourly_amount")
    def _compute_hourly_cost(self):
        for category in self:
            hours = category.step_standard_monthly_hours
            fuel = category.step_fuel_liters_per_hour * category.step_fuel_unit_cost
            consumption = category.step_monthly_consumption_ids._cost_per_hour(hours)
            provision = category.step_monthly_provision_ids._cost_per_hour(hours)
            category.step_fuel_hour_cost = fuel
            category.step_consumption_hour_cost = consumption
            category.step_provision_hour_cost = provision
            category.step_standard_hour_cost = fuel + consumption + provision


class MachineryCategoryCostLine(models.Model):
    _name = "step.machinery.category.cost.line"
    _description = "Componente de costo de categoría de maquinaria"
    _check_company_auto = True

    category_id = fields.Many2one("fleet.vehicle.model.category", required=True, ondelete="cascade", index=True)
    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company, index=True)
    kind = fields.Selection([("consumption", "Consumo"), ("provision", "Provisión")], required=True)
    name = fields.Char(string="Nombre")
    service_id = fields.Many2one("type.service.machinery", string="Concepto maquinaria",
                                required=True, check_company=True, ondelete="restrict")
    monthly_amount = fields.Float(string="Monto mensual")
    hourly_amount = fields.Float(string="Costo por hora")

    kilometer_amount = fields.Float(string="Costo por kilómetro", compute="_compute_kilometer_amount")

    @api.depends("monthly_amount", "company_id", "category_id.step_standard_monthly_kilometers")
    @api.depends_context("company")
    def _compute_kilometer_amount(self):
        for line in self:
            distance = line.category_id.with_company(line.company_id).step_standard_monthly_kilometers
            line.kilometer_amount = line.monthly_amount / distance if distance > 0 else 0

    def _cost_per_hour(self, hours):
        explicit = sum(self.mapped("hourly_amount"))
        if explicit or not hours:
            return explicit
        return sum(self.mapped("monthly_amount")) / hours
