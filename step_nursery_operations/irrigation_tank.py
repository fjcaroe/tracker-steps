from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError


class NurseryTankLocation(models.Model):
    _inherit = "stock.location"

    step_nursery_tank_id = fields.Many2one(
        "step.machinery.implement", string="Estanque de riego", check_company=True,
        ondelete="restrict", copy=False,
    )

    _sql_constraints = [
        ("nursery_tank_unique", "UNIQUE(step_nursery_tank_id)",
         "El estanque ya tiene una ubicación. Revise también las ubicaciones archivadas."),
    ]

    @api.constrains("step_nursery_tank_id", "location_id", "company_id", "usage", "scrap_location")
    def _check_nursery_tank(self):
        for location in self.filtered("step_nursery_tank_id"):
            tank = location.step_nursery_tank_id
            warehouse = location.warehouse_id
            if (not tank.is_bpa or tank.company_id != location.company_id
                    or location.usage != "internal" or location.scrap_location
                    or not warehouse or warehouse.company_id != location.company_id):
                raise ValidationError(_("Vincule un estanque BPA a una ubicación interna de su almacén y empresa."))
            # A reservation from the warehouse includes all its descendants.
            if location.parent_path.startswith(warehouse.lot_stock_id.parent_path):
                raise ValidationError(_("Sitúe el estanque fuera de la rama de existencias de la bodega, "
                                        "directamente bajo la vista del almacén."))

    def write(self, vals):
        if "step_nursery_tank_id" in vals:
            changing = self.filtered(lambda loc: loc.step_nursery_tank_id
                                     and loc.step_nursery_tank_id.id != vals["step_nursery_tank_id"])
            if changing and (self.env["stock.move"].search_count([
                "|", ("location_id", "in", changing.ids), ("location_dest_id", "in", changing.ids),
            ], limit=1) or self.env["stock.picking"].search_count([
                ("step_nursery_load_tank_id", "!=", False), ("location_dest_id", "in", changing.ids),
            ], limit=1)):
                raise ValidationError(_("Conserve el estanque vinculado a los movimientos históricos de esta ubicación."))
        return super().write(vals)

    def _check_nursery_tank_access(self):
        self.ensure_one()
        self.check_access("read")
        if (not self.env.user.has_group("step_nursery_operations.group_nursery_operator")
                or not self.env.user.has_group("stock.group_stock_user")
                or self.company_id != self.env.company):
            raise AccessError(_("Seleccione un estanque de la empresa activa con permisos de Vivero e Inventario."))
        if not self.step_nursery_tank_id:
            raise UserError(_("Vincule primero el estanque de riego."))

    def action_nursery_tank_load(self):
        """Open an empty internal transfer. Only Inventory validates stock movements."""
        self._check_nursery_tank_access()
        self.env.cr.execute("SELECT id FROM stock_location WHERE id = %s FOR UPDATE", (self.id,))
        self.invalidate_recordset()
        self._check_nursery_tank_access()
        self._check_nursery_tank()
        warehouse = self.warehouse_id
        kind = warehouse.int_type_id
        if (not self.active or not warehouse.active or not warehouse.lot_stock_id.active
                or not kind.active or kind.code != "internal"):
            raise UserError(_("Revise la ubicación y el tipo de traslado interno del almacén."))
        pickings = self.env["stock.picking"]
        pickings.check_access("create")
        transfer = pickings.search([
            ("company_id", "=", self.company_id.id), ("picking_type_id", "=", kind.id),
            ("step_nursery_load_tank_id", "=", self.step_nursery_tank_id.id),
            ("location_dest_id", "=", self.id), ("create_uid", "=", self.env.uid), ("state", "=", "draft"),
        ], limit=1)
        if transfer:
            transfer._check_nursery_load_route()
        else:
            transfer = pickings.create({
                "company_id": self.company_id.id, "picking_type_id": kind.id,
                "location_id": warehouse.lot_stock_id.id, "location_dest_id": self.id,
                "step_nursery_load_tank_id": self.step_nursery_tank_id.id,
                "origin": _("Carga de estanque %s") % self.step_nursery_tank_id.display_name,
            })
        return {
            "type": "ir.actions.act_window", "name": _("Carga de estanque"),
            "res_model": "stock.picking", "res_id": transfer.id,
            "views": [(self.env.ref("stock.view_picking_form").id, "form")], "target": "current",
        }

    def action_nursery_tank_stock(self):
        self._check_nursery_tank_access()
        return {
            "type": "ir.actions.act_window", "name": _("Existencias de %s") % self.step_nursery_tank_id.display_name,
            "res_model": "stock.quant", "target": "current",
            "views": [(self.env.ref("step_nursery_operations.view_nursery_tank_quant_list").id, "list")],
            "domain": [("company_id", "=", self.company_id.id), ("location_id", "=", self.id),
                       "|", ("quantity", "!=", 0), ("reserved_quantity", "!=", 0)],
        }

    def action_nursery_tank_transfers(self):
        self._check_nursery_tank_access()
        return {
            "type": "ir.actions.act_window", "name": _("Traslados al estanque"),
            "res_model": "stock.picking", "views": [(False, "list"), (False, "form")],
            "domain": [("company_id", "=", self.company_id.id), ("location_dest_id", "=", self.id),
                       ("picking_type_code", "=", "internal")],
            "context": {"create": False}, "target": "current",
        }


class NurseryTankLoad(models.Model):
    _inherit = "stock.picking"

    step_nursery_load_tank_id = fields.Many2one(
        "step.machinery.implement", string="Carga de estanque", copy=False,
        check_company=True, readonly=True, ondelete="restrict", index=True,
    )

    def copy_data(self, default=None):
        values = super().copy_data(default=default)
        # Carry the tank link only to the outstanding part of a split transfer.
        if default and default.get("backorder_id"):
            for picking, vals in zip(self, values):
                if picking.step_nursery_load_tank_id and picking.id == default["backorder_id"]:
                    vals["step_nursery_load_tank_id"] = picking.step_nursery_load_tank_id.id
        return values

    @api.constrains("step_nursery_load_tank_id", "picking_type_id", "location_id", "location_dest_id")
    def _check_nursery_load_route(self):
        for picking in self.filtered("step_nursery_load_tank_id"):
            source, target = picking.location_id, picking.location_dest_id
            target._check_nursery_tank()
            warehouse = target.warehouse_id
            if (not target.active or target.company_id != picking.company_id
                    or target.step_nursery_tank_id != picking.step_nursery_load_tank_id
                    or not warehouse.active or not warehouse.lot_stock_id.active
                    or not picking.picking_type_id.active or picking.picking_type_id != warehouse.int_type_id
                    or not source.active or source.company_id != picking.company_id
                    or source.usage != "internal" or source.scrap_location
                    or not source.parent_path.startswith(warehouse.lot_stock_id.parent_path)):
                raise ValidationError(_("La carga requiere ubicaciones activas de la misma empresa, "
                                        "desde la bodega del almacén al estanque seleccionado."))

    def _action_done(self):
        loads = self.filtered("step_nursery_load_tank_id")
        loads._check_nursery_load_route()
        for picking in loads:
            if picking.owner_id:
                raise ValidationError(_("El estanque solo admite existencias propias, sin propietario externo."))
            for line in picking.move_line_ids.filtered(lambda row: row.state != "cancel" and row.quantity):
                source, product = line.location_id, line.product_id
                if (line.location_dest_id != picking.location_dest_id or not source.active
                        or source.usage != "internal" or source.scrap_location
                        or source.company_id != picking.company_id
                        or not source.parent_path.startswith(picking.location_id.parent_path)):
                    raise ValidationError(_("Revise el origen y el destino de cada línea de la carga."))
                if not product.active or not product.is_bpa or not product.is_storable:
                    raise ValidationError(_("Seleccione insumos BPA activos con control de existencias."))
                if line.owner_id or line.move_id.restrict_partner_id or product.categ_id.step_nursery_consigned_seed:
                    raise ValidationError(_("La carga no admite insumos de terceros ni en custodia."))
                if line.result_package_id:
                    raise ValidationError(_("Deje el paquete de destino vacío para reservar el insumo desde el estanque."))
        return super()._action_done()
