import math

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError


class UnitOfMeasure(models.Model):
    _inherit = "uom.uom"

    step_quality_basis = fields.Selection([
        ("tray", "Bandejas"), ("plant", "Plantas"), ("weight", "Kilos"), ("unit", "Unidades"),
    ], string="Medición de calidad de vivero")

    @api.model
    def _configure_nursery_quality_units(self):
        units = self.with_context(lang="en_US")
        unit = self.env.ref("uom.product_uom_unit")
        kg = self.env.ref("uom.product_uom_kgm")
        plant = units.search([("name", "in", ["Plantas", "Plants"]),
                              ("category_id", "=", unit.category_id.id)], limit=1)
        if not plant:
            plant = units.create({"name": "Plantas", "category_id": unit.category_id.id,
                                  "uom_type": "bigger", "factor": 1, "rounding": 1})
        tray = units.search([("name", "in", ["Bandejas", "Trays"]), ("uom_type", "=", "reference")], limit=1)
        if not tray:
            category = self.env["uom.category"].create({"name": "Bandejas"})
            tray = units.create({"name": "Bandejas", "category_id": category.id, "uom_type": "reference",
                                 "rounding": 1})
        for record, basis in ((unit, "unit"), (kg, "weight"), (plant, "plant"), (tray, "tray")):
            if record.step_quality_basis != basis:
                record.step_quality_basis = basis


class ManufacturingOrder(models.Model):
    _inherit = "mrp.production"

    def _step_nursery_quality_totals(self):
        self.ensure_one()
        plans = self.step_nursery_plan_ids
        if plans:
            return sum(plans.mapped("tray_count")), sum(plans.mapped("sowing_units"))
        output_unit = self.product_uom_id
        if output_unit.step_quality_basis == "tray":
            return self.product_qty, 0
        unit = self.env.ref("uom.product_uom_unit")
        plants = output_unit._compute_quantity(self.product_qty, unit, round=False) if (
            output_unit.category_id == unit.category_id
        ) else 0
        tray_moves = self.move_raw_ids.filtered(
            lambda move: move.state != "cancel" and move.product_id.step_nursery_returnable_tray
        )
        trays = sum(move.product_uom._compute_quantity(
            move.product_uom_qty, move.product_id.uom_id, round=False,
        ) for move in tray_moves)
        return trays, plants


class QualityCheck(models.Model):
    _inherit = "quality.check"

    step_nursery_quality = fields.Boolean(compute="_compute_step_nursery_quality")
    step_nursery_quality_product_mismatch = fields.Boolean(compute="_compute_step_nursery_quality")
    step_nursery_measurement_ids = fields.One2many(
        "step.nursery.quality.measurement", "check_id", string="Mediciones de vivero",
    )

    @api.depends("company_id.step_nursery_company", "production_id.product_id", "product_id")
    def _compute_step_nursery_quality(self):
        for check in self:
            check.step_nursery_quality = bool(check.company_id.step_nursery_company and check.production_id)
            check.step_nursery_quality_product_mismatch = bool(
                check.step_nursery_quality and check.product_id and check.product_id != check.production_id.product_id
            )


class NurseryQualityVariable(models.Model):
    _name = "step.nursery.quality.variable"
    _description = "Variable de calidad de vivero"
    _order = "control_stage, name, id"

    name = fields.Char(string="Variable", required=True)
    company_id = fields.Many2one(
        "res.company", string="Compañía", required=True, index=True, default=lambda self: self.env.company,
    )
    active = fields.Boolean(default=True)
    control_stage = fields.Selection([
        ("receipt", "Recepción"), ("production", "Producción"), ("dispatch", "Despacho"),
    ], string="Punto de control", required=True)
    point_line_ids = fields.One2many("step.nursery.quality.point.variable", "variable_id")

    _sql_constraints = [
        ("unique_company_variable", "UNIQUE(company_id, control_stage, name)",
         "La variable ya existe para ese punto de control y compañía."),
    ]

    @api.constrains("company_id")
    def _check_variable_company(self):
        for variable in self:
            if not variable.company_id.step_nursery_company:
                raise ValidationError(_("Seleccione una compañía que tenga habilitada la operación de vivero."))
            if any(line.company_id != variable.company_id for line in variable.point_line_ids):
                raise ValidationError(_("La variable debe pertenecer a la compañía de sus puntos de control."))


class QualityPoint(models.Model):
    _inherit = "quality.point"

    step_nursery_company = fields.Boolean(related="company_id.step_nursery_company")
    step_nursery_variable_ids = fields.One2many(
        "step.nursery.quality.point.variable", "point_id", string="Variables",
    )

    @api.constrains("company_id")
    def _check_nursery_variable_company(self):
        self.step_nursery_variable_ids._check_company()


class NurseryQualityPointVariable(models.Model):
    _name = "step.nursery.quality.point.variable"
    _description = "Variable configurada en un punto de control de vivero"
    _order = "id"
    _check_company_auto = True

    point_id = fields.Many2one("quality.point", required=True, index=True, ondelete="cascade")
    company_id = fields.Many2one(related="point_id.company_id", store=True, index=True)
    variable_id = fields.Many2one(
        "step.nursery.quality.variable", string="Variable", required=True, check_company=True,
        ondelete="restrict",
    )
    acceptance_rate = fields.Float(string="% aceptación")
    lot_sample_rate = fields.Float(string="% de muestra del lote")
    measurement_uom_id = fields.Many2one(
        "uom.uom", string="Unidad de medición de vivero", ondelete="restrict",
        domain=[("step_quality_basis", "!=", False)],
    )
    _sql_constraints = [
        ("unique_point_variable", "UNIQUE(point_id, variable_id)", "El punto ya tiene esa variable."),
        ("valid_rates", "CHECK(acceptance_rate BETWEEN 0 AND 1 AND lot_sample_rate BETWEEN 0 AND 1)",
         "Los porcentajes deben estar entre 0 y 100 %."),
    ]

    @api.constrains("point_id", "measurement_uom_id")
    def _check_nursery_configuration(self):
        for line in self:
            if not line.point_id.step_nursery_company:
                raise ValidationError(_("Seleccione un punto de control de una compañía de vivero."))
            if line.measurement_uom_id and not line.measurement_uom_id.step_quality_basis:
                raise ValidationError(_("Seleccione una unidad del maestro de calidad de vivero."))


class NurseryQualityMeasurement(models.Model):
    _name = "step.nursery.quality.measurement"
    _description = "Medición del control de calidad de vivero"
    _check_company_auto = True

    check_id = fields.Many2one("quality.check", required=True, index=True, ondelete="cascade")
    company_id = fields.Many2one(related="check_id.company_id", store=True, index=True)
    production_id = fields.Many2one(related="check_id.production_id", store=True, index=True)
    product_id = fields.Many2one(related="check_id.product_id", string="Producto")
    product_uom_id = fields.Many2one(related="product_id.uom_id", string="UdM")
    total_trays = fields.Float(string="Total bandejas", compute="_compute_totals", compute_sudo=True)
    total_plants = fields.Float(string="Total plantas", compute="_compute_totals", compute_sudo=True)
    labor_id = fields.Many2one("product.template", string="Tarea", required=True, check_company=True,
                              domain=[("is_labor", "=", True)], ondelete="restrict")
    sample_trays = fields.Integer(string="Muestra bandejas")
    sample_plants = fields.Integer(string="Muestra plantas")
    measurement_uom_id = fields.Many2one(
        "uom.uom", string="Unidad de medición", required=True, ondelete="restrict",
        domain=[("step_quality_basis", "!=", False)],
    )
    allowed_variable_ids = fields.Many2many(
        "step.nursery.quality.variable", compute="_compute_allowed_variables",
    )
    variable_id = fields.Many2one(
        "step.nursery.quality.variable", string="Variable", check_company=True, ondelete="restrict",
        domain="[('id', 'in', allowed_variable_ids)]",
    )
    failure_qty = fields.Float(string="Cantidad de fallas", digits="Product Unit of Measure")
    has_failure_rate = fields.Boolean(compute="_compute_rate")
    failure_rate = fields.Float(string="% de fallas", compute="_compute_rate")

    @api.depends("production_id.product_qty", "production_id.product_uom_id",
                 "production_id.step_nursery_plan_ids.tray_count",
                 "production_id.step_nursery_plan_ids.sowing_units",
                 "production_id.move_raw_ids.product_uom_qty", "production_id.move_raw_ids.state",
                 "production_id.move_raw_ids.product_id.step_nursery_returnable_tray")
    def _compute_totals(self):
        for line in self:
            line.total_trays, line.total_plants = (
                line.production_id._step_nursery_quality_totals() if line.production_id else (0, 0)
            )

    @api.depends("check_id.point_id.step_nursery_variable_ids.variable_id")
    def _compute_allowed_variables(self):
        for line in self:
            line.allowed_variable_ids = line.check_id.point_id.step_nursery_variable_ids.variable_id

    @api.constrains("variable_id", "check_id")
    def _check_point_variable(self):
        for line in self:
            if line.variable_id and line.variable_id not in line.allowed_variable_ids:
                raise ValidationError(_("Seleccione una variable configurada para el punto de este control."))

    @api.depends("sample_trays", "sample_plants", "measurement_uom_id.step_quality_basis", "failure_qty")
    def _compute_rate(self):
        for line in self:
            basis = line.measurement_uom_id.step_quality_basis
            denominator = {"tray": line.sample_trays, "plant": line.sample_plants}.get(basis, 0)
            line.has_failure_rate = bool(denominator)
            line.failure_rate = line.failure_qty / denominator if denominator else 0

    @api.model_create_multi
    def create(self, vals_list):
        check_ids = sorted({values["check_id"] for values in vals_list if values.get("check_id")})
        self.env["quality.check"].browse(check_ids).check_access("write")
        return super().create(vals_list)

    def write(self, values):
        self.check_id.check_access("write")
        if "check_id" in values:
            raise ValidationError(_("La medición pertenece al control de calidad que la originó."))
        return super().write(values)

    def unlink(self):
        self.check_id.check_access("write")
        return super().unlink()

    @api.constrains("check_id", "labor_id", "sample_trays", "sample_plants", "measurement_uom_id", "failure_qty")
    def _check_measurement(self):
        for line in self:
            if not line.check_id.step_nursery_quality:
                raise ValidationError(_("La medición requiere una orden de fabricación de una empresa de vivero."))
            if not line.labor_id.is_labor or not line.measurement_uom_id.step_quality_basis:
                raise ValidationError(_("Seleccione una labor y una unidad del maestro de calidad de vivero."))
            if min(line.sample_trays, line.sample_plants, line.failure_qty) < 0 or not math.isfinite(line.failure_qty):
                raise ValidationError(_("Las cantidades deben ser finitas y no negativas."))
            if (line.total_trays and line.sample_trays > line.total_trays
                    or line.total_plants and line.sample_plants > line.total_plants):
                raise ValidationError(_("La muestra no puede superar el total de la orden."))
            samples = {"tray": line.sample_trays, "plant": line.sample_plants}
            basis = line.measurement_uom_id.step_quality_basis
            if basis in samples and line.failure_qty > samples[basis]:
                raise ValidationError(_("La cantidad de fallas no puede superar la muestra inspeccionada."))
