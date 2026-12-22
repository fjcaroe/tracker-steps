from math import isfinite

from odoo import _, api, Command, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import float_compare, float_round


APPLICATION_METHODS = [("irrigation", "Riego"), ("pump", "Aplicación con bomba")]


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

    step_nursery_stage_product_id = fields.Many2one(
        "product.product", string="Producto obtenido en esta OT", check_company=True, ondelete="restrict", copy=False,
    )
    step_nursery_stage_species_ids = fields.Many2many("step.especie", compute="_compute_nursery_stage_product")
    step_nursery_output_product_id = fields.Many2one(
        "product.product", string="Producto obtenido", compute="_compute_nursery_stage_product",
    )

    @api.depends("step_nursery_stage_product_id", "operation_id.step_nursery_output_product_id",
                 "production_id.step_nursery_plan_ids.cycle_id.species_id")
    def _compute_nursery_stage_product(self):
        for order in self:
            order.step_nursery_stage_species_ids = order.production_id.step_nursery_plan_ids.cycle_id.species_id
            order.step_nursery_output_product_id = (order.step_nursery_stage_product_id
                                                    or order.operation_id.step_nursery_output_product_id)

    def write(self, vals):
        if "step_nursery_stage_product_id" in vals:
            for order in self:
                if order.state in ("done", "cancel") or order.step_nursery_stage_output_ids:
                    raise ValidationError(_("El producto de una OT cerrada o con producción registrada no se puede cambiar."))
        return super().write(vals)

    @api.constrains("step_nursery_stage_product_id")
    def _check_nursery_stage_product(self):
        for order in self.filtered("step_nursery_stage_product_id"):
            order._step_nursery_output_product()
    step_nursery_stage_output_ids = fields.One2many(
        "step.nursery.event", "workorder_id", string="Producción", domain=[("kind", "=", "stage_output")],
        copy=False,
    )

    def action_nursery_register_component(self):
        self.ensure_one()
        self.check_access("write")
        self._check_nursery_component_open()
        return {
            "type": "ir.actions.act_window", "name": _("Registrar consumo real"),
            "res_model": "step.nursery.component.register", "view_mode": "form", "target": "new",
            "context": {"default_workorder_id": self.id, "default_parent_production_id": self.production_id.id},
        }

    def _check_nursery_component_open(self):
        self.ensure_one()
        if (not self.step_is_nursery_manufacturing or self.state in ("done", "cancel")
                or self.production_id.state not in ("confirmed", "progress", "to_close")):
            raise UserError(_("La OT y su fabricación deben estar abiertas para registrar componentes."))
        self._check_nursery_approval()

    def _step_nursery_output_product(self):
        self.ensure_one()
        self.check_access("write")
        product = self.step_nursery_output_product_id
        species = self.step_nursery_stage_species_ids
        if (not self.step_is_nursery_manufacturing or self.state in ("done", "cancel") or not product
                or not product.active or not species or species - product.step_nursery_output_species_ids
                or not (product.step_nursery_raw_output or product.step_nursery_wip_output)
                or product.product_tmpl_id == self.production_id.product_id.product_tmpl_id
                or (product.company_id and product.company_id != self.company_id)):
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
    step_nursery_output_consumption_ids = fields.One2many(
        "stock.move", "step_nursery_output_event_id", string="Consumos en la OT", readonly=True,
    )
    step_nursery_output_consumed_qty = fields.Float(
        string="Consumido en OT", compute="_compute_stage_output_consumed", digits="Product Unit of Measure",
    )

    @api.depends("step_nursery_output_consumption_ids.state", "step_nursery_output_consumption_ids.quantity")
    def _compute_stage_output_consumed(self):
        for event in self:
            event.step_nursery_output_consumed_qty = sum(
                move.product_uom._compute_quantity(move.quantity, event.uom_id)
                for move in event.step_nursery_output_consumption_ids if move.state == "done"
            )

    def action_step_nursery_output_consume(self):
        self.ensure_one()
        self.check_access("write")
        if self.kind != "stage_output" or self.step_nursery_output_production_id.state != "done":
            raise UserError(_("Termine primero la fabricación de la materia prima para consumir sus existencias."))
        return {"type": "ir.actions.act_window", "name": _("Consumo inmediato en la OT"),
                "res_model": "step.nursery.output.consume", "view_mode": "form", "target": "new",
                "context": {"default_event_id": self.id}}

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
            order._check_nursery_approval()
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


class NurseryOutputConsume(models.TransientModel):
    _name = "step.nursery.output.consume"
    _description = "Consumo inmediato de materia prima producida"

    event_id = fields.Many2one("step.nursery.event", required=True, readonly=True)
    production_id = fields.Many2one(related="event_id.production_id")
    workorder_id = fields.Many2one(related="event_id.workorder_id")
    product_id = fields.Many2one(related="event_id.material_id")
    uom_id = fields.Many2one(related="event_id.uom_id")
    quantity = fields.Float(string="Cantidad a consumir", required=True, digits="Product Unit of Measure")
    component_id = fields.Many2one("stock.move", string="Componente pendiente de la MO",
        help="Se descuenta esta cantidad pendiente para evitar un segundo consumo. Si no existe, se añade el consumo real a la MO.")
    consumption_move_id = fields.Many2one("stock.move", readonly=True)

    @api.model
    def default_get(self, names):
        values = super().default_get(names)
        event = self.env["step.nursery.event"].browse(values.get("event_id")).exists()
        if event:
            values["quantity"] = max(0, event.quantity - event.step_nursery_output_consumed_qty)
            pending = event.production_id.move_raw_ids.filtered(lambda move: move.product_id == event.material_id
                and move.state not in ("done", "cancel") and not move.picked
                and (not move.operation_id or move.operation_id == event.workorder_id.operation_id))
            values["component_id"] = pending[:1].id
        return values

    def action_consume(self):
        self.ensure_one()
        self.check_access("write")
        self.env.cr.execute("SELECT id FROM step_nursery_output_consume WHERE id=%s FOR UPDATE", (self.id,))
        self.invalidate_recordset()
        if self.consumption_move_id:
            return {"type": "ir.actions.act_window_close"}
        event = self.event_id
        event.check_access("write")
        self.env.cr.execute("SELECT id FROM step_nursery_event WHERE id=%s FOR UPDATE", (event.id,))
        self.env.cr.execute("SELECT id FROM mrp_production WHERE id=%s FOR UPDATE", (event.production_id.id,))
        event.invalidate_recordset()
        parent = event.production_id
        parent.invalidate_recordset()
        parent.check_access("write")
        if (event.kind != "stage_output" or event.step_nursery_output_kind != "raw"
                or event.step_nursery_output_production_id.state != "done"
                or parent.state not in ("confirmed", "progress", "to_close")
                or event.workorder_id.state in ("done", "cancel")):
            raise UserError(_("La fabricación de materia prima debe estar terminada y la OT de destino abierta."))
        rounding = event.uom_id.rounding
        produced = event.step_nursery_output_production_id.move_finished_ids.filtered(
            lambda move: move.product_id == event.material_id and move.state == "done")
        produced_qty = sum(move.product_uom._compute_quantity(move.quantity, event.uom_id) for move in produced)
        if (not isfinite(self.quantity) or float_compare(self.quantity, 0, precision_rounding=rounding) <= 0
                or float_compare(self.quantity, produced_qty - event.step_nursery_output_consumed_qty,
                                 precision_rounding=rounding) > 0):
            raise ValidationError(_("Indique una cantidad positiva que no supere la producción aún sin consumir."))
        pending = self.component_id
        if pending:
            pending.invalidate_recordset()
            pending.check_access("write")
            if (pending.raw_material_production_id != parent or pending.product_id != event.material_id
                    or pending.state in ("done", "cancel") or pending.picked or pending._step_seed_custody()
                    or (pending.operation_id and pending.operation_id != event.workorder_id.operation_id)):
                raise ValidationError(_("Seleccione un componente propio pendiente de esta OT y del mismo producto."))
            demand = event.uom_id._compute_quantity(self.quantity, pending.product_uom)
            if float_compare(demand, pending.product_uom_qty, precision_rounding=pending.product_uom.rounding) > 0:
                raise ValidationError(_("El consumo supera la cantidad pendiente del componente seleccionado."))
            pending._do_unreserve()
            pending.product_uom_qty -= demand
        native = self.env["stock.move"].create({
            "name": parent.name, "product_id": event.material_id.id,
            "product_uom": event.uom_id.id, "product_uom_qty": self.quantity,
            "company_id": event.company_id.id, "raw_material_production_id": parent.id,
            "workorder_id": event.workorder_id.id, "operation_id": event.workorder_id.operation_id.id,
            "location_id": parent.location_src_id.id, "location_dest_id": parent.production_location_id.id,
            "manual_consumption": True, "picked": False,
            "step_nursery_output_event_id": event.id,
        })
        native._action_confirm(merge=False)
        native._do_unreserve()
        need = event.uom_id._compute_quantity(self.quantity, event.material_id.uom_id)
        for line in produced.move_line_ids:
            if line.location_dest_id != parent.location_src_id or line.owner_id:
                continue
            reserved = native._update_reserved_quantity(need, line.location_dest_id,
                lot_id=line.lot_id, package_id=line.result_package_id, strict=True)
            need -= reserved
            if float_compare(need, 0, precision_rounding=event.material_id.uom_id.rounding) <= 0:
                break
        if float_compare(need, 0, precision_rounding=event.material_id.uom_id.rounding) > 0:
            raise UserError(_("No hay suficientes existencias libres de esa producción en el origen de la MO. Revise lotes y ubicaciones."))
        native.picked = True
        native._action_done()
        self.consumption_move_id = native
        return {"type": "ir.actions.act_window_close"}


class NurseryComponentRegister(models.TransientModel):
    _name = "step.nursery.component.register"
    _description = "Registro de componente de la OT"

    parent_production_id = fields.Many2one("mrp.production", string="Fabricación", readonly=True)
    workorder_id = fields.Many2one("mrp.workorder", string="Orden de trabajo", required=True)
    company_id = fields.Many2one(related="workorder_id.company_id")
    component_id = fields.Many2one("stock.move", string="Componente pendiente")
    product_id = fields.Many2one("product.product", string="Producto", required=True)
    uom_id = fields.Many2one(related="product_id.uom_id", string="UdM")
    quantity = fields.Float(string="Cantidad real", required=True, digits="Product Unit of Measure")
    registered_move_id = fields.Many2one("stock.move", readonly=True, copy=False)
    method = fields.Selection([("component", "Componente habitual")] + APPLICATION_METHODS,
                              string="Uso del insumo", default="component", required=True)
    source_id = fields.Many2one("stock.location", string="Origen del insumo")
    tank_id = fields.Many2one(related="source_id.step_nursery_tank_id", string="Estanque")
    tracking = fields.Selection(related="product_id.tracking")
    lot_id = fields.Many2one("stock.lot", string="Lote del insumo")

    @api.onchange("workorder_id")
    def _onchange_workorder(self):
        self.component_id = False
        self.product_id = False
        self.quantity = 0
        self.source_id = False
        self.lot_id = False

    @api.onchange("method")
    def _onchange_method(self):
        if self.method == "component":
            self.source_id = False
            self.lot_id = False

    @api.onchange("product_id")
    def _onchange_insumo(self):
        self.lot_id = False

    @api.onchange("component_id")
    def _onchange_component(self):
        if self.component_id:
            self.product_id = self.component_id.product_id
            self.quantity = self.component_id.product_uom._compute_quantity(
                self.component_id.quantity or self.component_id.product_uom_qty, self.product_id.uom_id)

    def _check_application(self):
        product, source, lot = self.product_id, self.source_id, self.lot_id
        if not product.is_bpa or not product.is_storable or product.categ_id.step_nursery_consigned_seed:
            raise ValidationError(_("Seleccione un insumo BPA con control de existencias y sin custodia."))
        if not source or source.usage != "internal" or not source.active or source.company_id != self.company_id:
            raise ValidationError(_("Indique el origen interno del insumo en la empresa de la OT."))
        source.check_access("read")
        if lot:
            lot.check_access("read")
        if (bool(lot) != (product.tracking != "none") or
                (lot and (lot.product_id != product or lot.company_id != self.company_id))):
            raise ValidationError(_("El lote debe corresponder al insumo y a la empresa de la OT."))
        if abs(self.quantity - float_round(self.quantity, precision_rounding=product.uom_id.rounding)) > 1e-8:
            raise ValidationError(_("Revise la precisión de la cantidad en la unidad del producto."))

    def action_register(self):
        self.ensure_one()
        self.check_access("write")
        self.env.cr.execute("SELECT id FROM step_nursery_component_register WHERE id=%s FOR UPDATE", (self.id,))
        self.invalidate_recordset()
        if self.registered_move_id:
            return {"type": "ir.actions.act_window_close"}
        order = self.workorder_id
        order.check_access("write")
        production = order.production_id
        production.check_access("write")
        self.env.cr.execute("SELECT id FROM mrp_production WHERE id=%s FOR UPDATE", (production.id,))
        self.env.cr.execute("SELECT id FROM mrp_workorder WHERE id=%s FOR UPDATE", (order.id,))
        production.invalidate_recordset()
        order.invalidate_recordset()
        order._check_nursery_component_open()
        if ((self.parent_production_id and production != self.parent_production_id)
                or order.company_id != self.env.company):
            raise ValidationError(_("La OT debe pertenecer a la fabricación seleccionada y a la empresa activa."))
        product = self.product_id
        if (not product.active or product.type != "consu" or product == production.product_id
                or (product.company_id and product.company_id != order.company_id)
                or not isfinite(self.quantity)
                or float_compare(self.quantity, 0, precision_rounding=product.uom_id.rounding) <= 0):
            raise ValidationError(_("Seleccione un componente válido de la empresa y una cantidad positiva."))
        move = self.component_id
        if self.method in ("irrigation", "pump"):
            self._check_application()
            self.registered_move_id = order._nursery_register_bpa_material(
                product, self.lot_id, self.quantity,
                {"step_nursery_manual_method": self.method, "step_nursery_manual_at": fields.Datetime.now()},
                source=self.source_id, component=move,
            )
            return {"type": "ir.actions.act_window_close"}
        if move:
            if move not in order._step_offline_components() or move.product_id != product:
                raise ValidationError(_("Seleccione un componente pendiente de esta OT."))
        else:
            if product.tracking != "none":
                raise ValidationError(_("Añada los componentes con seguimiento de lotes en la MO y reserve su lote antes de registrar el consumo."))
            if order._step_offline_components().filtered(lambda pending: pending.product_id == product):
                raise ValidationError(_("Seleccione el componente pendiente existente para registrar su consumo."))
            values = production._get_move_raw_values(product, self.quantity, product.uom_id, operation_id=order.operation_id.id)
            values.update({"workorder_id": order.id, "manual_consumption": True})
            move = self.env["stock.move"].create(values)
            move._action_confirm(merge=False)
        quantity = product.uom_id._compute_quantity(self.quantity, move.product_uom)
        order._step_offline_consume({
            "move": move.id, "quantity": quantity, "revision": fields.Datetime.to_string(move.write_date),
            "previous": move.quantity,
        })
        move.manual_consumption = True
        self.registered_move_id = move
        return {"type": "ir.actions.act_window_close"}


class NurseryOutputStockMove(models.Model):
    _inherit = "stock.move"

    step_nursery_manual_method = fields.Selection(
        APPLICATION_METHODS, string="Vía de consumo manual", readonly=True, copy=False,
    )
    step_nursery_manual_at = fields.Datetime(string="Registro en OT", readonly=True, copy=False)
    step_nursery_tank_id = fields.Many2one(related="location_id.step_nursery_tank_id", string="Estanque de origen")

    def _nursery_reserve_source(self, quantity, source, lot, *, exact=True):
        """Reserve company stock in the product's unit and in this exact location."""
        self.ensure_one()
        reserved = self._update_reserved_quantity(quantity, source, lot_id=lot or None, strict=exact)
        if (float_compare(reserved, quantity, precision_rounding=self.product_id.uom_id.rounding)
                or any((exact and line.location_id != source) or line.lot_id != lot or line.owner_id
                       for line in self.move_line_ids.filtered("quantity"))):
            raise UserError(_("No hay suficiente existencia libre de %s en la ubicación y lote indicados.")
                            % self.product_id.display_name)

    step_nursery_output_event_id = fields.Many2one(
        "step.nursery.event", string="Producción intermedia de origen", copy=False, check_company=True,
        ondelete="restrict", index=True,
    )


class NurseryOutputProduction(models.Model):
    _inherit = "mrp.production"

    def action_nursery_register_component(self):
        self.ensure_one()
        self.check_access("write")
        if self.company_id != self.env.company or not self.step_is_nursery_manufacturing or self.state not in (
                "confirmed", "progress", "to_close"):
            raise UserError(_("Seleccione una fabricación abierta de vivero de la empresa activa."))
        orders = self.workorder_ids.filtered(lambda order: order.state not in ("done", "cancel"))
        if not orders:
            raise UserError(_("No hay órdenes de trabajo abiertas para registrar consumos."))
        context = {"default_parent_production_id": self.id}
        if len(orders) == 1:
            context["default_workorder_id"] = orders.id
        return {
            "type": "ir.actions.act_window", "name": _("Registrar consumo real"),
            "res_model": "step.nursery.component.register", "view_mode": "form", "target": "new",
            "context": context,
        }

    def _step_nursery_unallocated_consumption(self):
        return self.move_raw_ids.filtered(lambda move: move.state == "done" and move.step_nursery_output_event_id
                                         and not move.move_line_ids.produce_line_ids)

    def _cal_price(self, consumed_moves):
        # Native MRP excludes components completed before closing the MO. Include
        # these once, until the native consumption/finished-lot relation is made.
        return super()._cal_price(consumed_moves | self._step_nursery_unallocated_consumption())

    def _post_inventory(self, cancel_backorder=False):
        early = {mo: mo._step_nursery_unallocated_consumption().move_line_ids for mo in self}
        before = self.move_finished_ids.move_line_ids.filtered(lambda line: line.state == "done")
        result = super()._post_inventory(cancel_backorder=cancel_backorder)
        for mo, lines in early.items():
            finished = mo.move_finished_ids.move_line_ids.filtered(lambda line: line.state == "done") - before
            if lines and finished:
                finished.write({"consume_line_ids": [Command.link(line.id) for line in lines]})
        return result
