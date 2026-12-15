from math import isfinite

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import float_compare


class ProductTemplate(models.Model):
    _inherit = "product.template"

    step_nursery_raw_output = fields.Boolean(string="Materia prima")
    step_nursery_wip_output = fields.Boolean(string="Producto en proceso")
    step_nursery_output_species_ids = fields.Many2many("step.especie", string="Especies")

    @api.constrains("type", "is_storable", "step_nursery_raw_output", "step_nursery_wip_output")
    def _check_nursery_output_type(self):
        for product in self:
            if product.step_nursery_raw_output and (product.step_nursery_wip_output or not product.is_storable):
                raise ValidationError(_("La materia prima debe ser inventariable y tener una sola clasificación."))
            if product.step_nursery_wip_output and product.type != "consu":
                raise ValidationError(_("El producto en proceso debe ser un bien."))


class NurseryRecipeOperation(models.Model):
    _inherit = "mrp.routing.workcenter"

    step_nursery_cycle_ids = fields.Many2many(
        "step.nursery.cycle", "step_nursery_cycle_operation_rel", "operation_id", "cycle_id",
    )
    step_nursery_output_species_ids = fields.Many2many(
        "step.especie", compute="_compute_step_nursery_output_species",
    )
    step_nursery_output_product_id = fields.Many2one(
        "product.product", string="Producto obtenido", check_company=True, ondelete="restrict",
    )

    @api.depends("step_nursery_cycle_ids.species_id")
    def _compute_step_nursery_output_species(self):
        for operation in self:
            operation.step_nursery_output_species_ids = operation.step_nursery_cycle_ids.species_id

    @api.constrains("step_nursery_output_product_id", "bom_id")
    def _check_nursery_output_product(self):
        for operation in self.filtered("step_nursery_output_product_id"):
            operation._check_company(["step_nursery_output_product_id"])
            product = operation.step_nursery_output_product_id
            if (not (product.step_nursery_raw_output or product.step_nursery_wip_output)
                    or not (product.step_nursery_output_species_ids & operation.step_nursery_output_species_ids)
                    or product.product_tmpl_id == operation.bom_id.product_tmpl_id):
                raise ValidationError(_("Elija una materia prima o un producto en proceso de la especie del ciclo."))


class NurseryWorkorder(models.Model):
    _inherit = "mrp.workorder"

    step_nursery_output_product_id = fields.Many2one(related="operation_id.step_nursery_output_product_id")
    step_nursery_stage_output_ids = fields.One2many(
        "step.nursery.event", "workorder_id", string="Producción", domain=[("kind", "=", "stage_output")],
        copy=False,
    )

    def _step_nursery_output_product(self):
        self.ensure_one()
        self.check_access("write")
        operation = self.operation_id
        operation._check_nursery_output_product()
        product = self.step_nursery_output_product_id
        species = self.production_id.step_nursery_plan_ids.cycle_id.species_id
        if (not self.step_is_nursery_manufacturing or self.state in ("done", "cancel") or not product
                or not product.active or species - product.step_nursery_output_species_ids):
            raise ValidationError(_("La OT debe estar abierta y tener un producto obtenido compatible con su especie."))
        return product


class NurseryStageOutput(models.Model):
    _inherit = "step.nursery.event"

    kind = fields.Selection(selection_add=[("stage_output", "Producción de etapa")], ondelete={"stage_output": "cascade"})
    step_nursery_output_kind = fields.Selection([("raw", "Materia prima"), ("wip", "Producto en proceso")])
    step_nursery_output_shift = fields.Integer(string="Turno")
    step_nursery_output_hours = fields.Float(string="Horas", digits=(16, 2))
    step_nursery_output_production_id = fields.Many2one(
        "mrp.production", string="Fabricación de materia prima", readonly=True, copy=False,
        check_company=True, ondelete="restrict",
        help="Fabricación nativa con receta propia. El ingreso y su valoración se realizan al terminarla.",
    )

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get("step_nursery_output_production_id"):
                raise ValidationError(_("Prepare la fabricación con Ingreso a inventario."))
            if vals.get("kind", self.env.context.get("default_kind")) != "stage_output":
                continue
            order = self.env["mrp.workorder"].browse(vals.get("workorder_id")).exists()
            if not order:
                raise ValidationError(_("Registre la producción desde una orden de trabajo."))
            product = order._step_nursery_output_product()
            vals.update({
                "kind": "stage_output", "production_id": order.production_id.id, "material_id": product.id,
                "uom_id": product.uom_id.id, "step_nursery_output_kind": "raw" if product.step_nursery_raw_output else "wip",
            })
        return super().create(vals_list)

    def write(self, vals):
        if "step_nursery_output_production_id" in vals:
            raise ValidationError(_("Prepare la fabricación con Ingreso a inventario."))
        outputs = self.filtered(lambda event: event.kind == "stage_output")
        immutable = {"kind", "production_id", "workorder_id", "material_id", "uom_id", "step_nursery_output_kind"}
        if vals.get("kind") == "stage_output" or (outputs and immutable.intersection(vals)):
            raise ValidationError(_("El producto, la unidad y la orden se fijan al registrar la producción."))
        outputs._check_stage_output_open()
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_stage_output(self):
        self.filtered(lambda event: event.kind == "stage_output")._check_stage_output_open()

    def _check_stage_output_open(self):
        for event in self:
            event.workorder_id.check_access("write")
            if event.step_nursery_output_production_id:
                raise ValidationError(_("La producción vinculada a una fabricación conserva sus cantidades y su origen."))
            if event.workorder_id.state in ("done", "cancel"):
                raise ValidationError(_("La producción de una orden de trabajo cerrada no se puede modificar."))

    def action_step_nursery_output_inventory(self):
        self.ensure_one()
        self.check_access("write")
        self.env.cr.execute("SELECT id FROM step_nursery_event WHERE id=%s FOR UPDATE", (self.id,))
        self.invalidate_recordset()
        production = self.step_nursery_output_production_id
        if not production:
            self._check_stage_output_open()
            if self.kind != "stage_output" or self.step_nursery_output_kind != "raw":
                raise UserError(_("El ingreso a inventario corresponde únicamente a materia prima."))
            source = self.production_id
            product = self.material_id
            if not product.active or not product.is_storable:
                raise UserError(_("La materia prima debe estar activa y ser inventariable."))
            bom = self.env["mrp.bom"]._bom_find(product, company_id=self.company_id.id, bom_type="normal")[product]
            if not bom:
                raise UserError(_("Configure una receta de fabricación para %s antes de ingresar su producción a inventario.",
                                  product.display_name))
            production = self.env["mrp.production"].with_company(self.company_id).create({
                "product_id": product.id, "product_qty": self.quantity, "product_uom_id": self.uom_id.id,
                "bom_id": bom.id, "company_id": self.company_id.id,
                "picking_type_id": source.picking_type_id.id,
                "location_src_id": source.location_src_id.id, "location_dest_id": source.location_dest_id.id,
                "origin": "%s / %s" % (source.name, self.workorder_id.step_nursery_reference),
            })
            # Only this action may establish the link; normal RPC writes remain blocked.
            super(NurseryStageOutput, self).write({"step_nursery_output_production_id": production.id})
        production.check_access("read")
        return {"type": "ir.actions.act_window", "name": _("Ingreso de materia prima"),
                "res_model": "mrp.production", "res_id": production.id, "view_mode": "form", "target": "current"}

    @api.constrains("kind", "quantity", "step_nursery_output_shift", "step_nursery_output_hours")
    def _check_stage_output(self):
        for event in self.filtered(lambda event: event.kind == "stage_output"):
            hours = event.step_nursery_output_hours
            if (not isfinite(event.quantity) or float_compare(event.quantity, 0, precision_rounding=event.uom_id.rounding) <= 0
                    or event.step_nursery_output_shift < 1 or not isfinite(hours) or not 0 < hours <= 24):
                raise ValidationError(_("Indique una cantidad positiva, un turno y hasta 24 horas de producción."))
