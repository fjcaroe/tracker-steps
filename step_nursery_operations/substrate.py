from math import isfinite

from odoo import _, api, Command, fields, models
from odoo.exceptions import AccessError, ValidationError
from odoo.tools import float_round


def _blend(liters, peat_liters, perlite_liters, peat_qty, perlite_qty, target, peat_bags, perlite_bags, method):
    """One full tray. Keep volume, bag count and stock quantities in separate units."""
    if not all(isfinite(n) and n > 0 for n in (liters, peat_liters, perlite_liters, peat_qty, perlite_qty)):
        return None
    if not 0 <= target < 100 or not all(isfinite(n) and n >= 0 for n in (peat_bags, perlite_bags)):
        return None
    peat_volume, perlite_volume = peat_bags * peat_liters, perlite_bags * perlite_liters
    actual = 100 * peat_volume / (peat_volume + perlite_volume) if peat_volume and perlite_volume else 0
    pct = target if method == "percent" else actual if method == "bags" else 0
    if not 0 < pct < 100:
        return None
    amounts = (liters * pct / 100 * peat_qty / peat_liters,
               liters * (100 - pct) / 100 * perlite_qty / perlite_liters)
    return (actual, amounts) if all(isfinite(n) and n > 0 for n in amounts) else None


class Tray(models.Model):
    _inherit = "product.product"

    step_nursery_tray_liters = fields.Float(string="Litros de sustrato por bandeja", digits=(16, 6))
    _sql_constraints = [
        ("nursery_volume_positive", "CHECK(step_nursery_tray_liters >= 0)", "Revise los litros por bandeja."),
    ]


class Bag(models.Model):
    _inherit = "product.packaging"

    step_nursery_bag_liters = fields.Float(string="Litros útiles por saco", digits=(16, 6))
    step_nursery_bag_unit_id = fields.Many2one(related="product_id.uom_id", string="Unidad de stock")
    _sql_constraints = [
        ("nursery_liters_positive", "CHECK(step_nursery_bag_liters >= 0)", "Revise los litros útiles del saco."),
    ]


class SubstrateLine(models.Model):
    _inherit = "mrp.bom.line"

    step_nursery_mix_role = fields.Selection([("peat", "Turba"), ("perlite", "Perlita")], copy=True, string="Sustrato")
    _sql_constraints = [
        ("nursery_mix_unique", "UNIQUE(bom_id, step_nursery_mix_role)", "Ya existe ese componente de sustrato."),
    ]


class SubstrateCycle(models.Model):
    _inherit = "step.nursery.cycle"

    mix_operation_id = fields.Many2one("mrp.routing.workcenter", string="Etapa de preparación", check_company=True, ondelete="restrict")
    mix_bom_id = fields.Many2one(related="mix_operation_id.bom_id", string="Receta")
    mix_tray_liters = fields.Float(related="tray_id.step_nursery_tray_liters", string="Litros por bandeja")
    mix_method = fields.Selection([("percent", "Porcentaje objetivo"), ("bags", "Proporción de los sacos")],
                                  string="Base de la receta", default="percent")
    peat_bag_id = fields.Many2one("product.packaging", string="Saco de turba", check_company=True, ondelete="restrict")
    perlite_bag_id = fields.Many2one("product.packaging", string="Saco de perlita", check_company=True, ondelete="restrict")
    peat_target = fields.Float(string="Turba objetivo (%)", digits=(9, 4))
    perlite_target = fields.Float(string="Perlita objetivo (%)", digits=(9, 4), compute="_compute_blend")
    peat_bags = fields.Float(string="Sacos de turba por mezcla", digits=(12, 4))
    perlite_bags = fields.Float(string="Sacos de perlita por mezcla", digits=(12, 4))
    peat_share = fields.Float(string="Turba según sacos (%)", digits=(9, 4), compute="_compute_blend")
    perlite_share = fields.Float(string="Perlita según sacos (%)", digits=(9, 4), compute="_compute_blend")
    peat_per_tray = fields.Float(string="Turba por bandeja", digits=(16, 8), compute="_compute_blend")
    perlite_per_tray = fields.Float(string="Perlita por bandeja", digits=(16, 8), compute="_compute_blend")
    peat_unit_id = fields.Many2one(related="peat_bag_id.product_id.uom_id", string="Unidad de turba")
    perlite_unit_id = fields.Many2one(related="perlite_bag_id.product_id.uom_id", string="Unidad de perlita")
    mix_unit_cost = fields.Float(string="Costo estimado por bandeja", compute="_compute_blend", digits=(16, 6))
    mix_cost_known = fields.Boolean(compute="_compute_blend")
    mix_ready = fields.Boolean(compute="_compute_blend")

    def _tray_blend(self):
        self.ensure_one()
        return _blend(self.mix_tray_liters, self.peat_bag_id.step_nursery_bag_liters,
                      self.perlite_bag_id.step_nursery_bag_liters, self.peat_bag_id.qty, self.perlite_bag_id.qty,
                      self.peat_target, self.peat_bags, self.perlite_bags, self.mix_method)

    @api.depends("mix_tray_liters", "peat_bag_id.step_nursery_bag_liters", "perlite_bag_id.step_nursery_bag_liters",
                 "peat_bag_id.qty", "perlite_bag_id.qty", "peat_target", "peat_bags", "perlite_bags", "mix_method",
                 "peat_bag_id.product_id.standard_price", "perlite_bag_id.product_id.standard_price", "company_id")
    def _compute_blend(self):
        for cycle in self:
            result = cycle._tray_blend()
            share, quantities = result or (0, (0, 0))
            cycle.mix_ready = bool(result)
            cycle.perlite_target = 100 - cycle.peat_target if 0 < cycle.peat_target < 100 else 0
            cycle.peat_share = share
            cycle.perlite_share = 100 - share if share else 0
            cycle.peat_per_tray, cycle.perlite_per_tray = quantities
            prices = [bag.product_id.with_company(cycle.company_id).standard_price if bag.product_id else 0
                      for bag in (cycle.peat_bag_id, cycle.perlite_bag_id)]
            cycle.mix_cost_known = bool(result) and all(price > 0 for price in prices)
            cycle.mix_unit_cost = sum(q * price for q, price in zip(quantities, prices)) if cycle.mix_cost_known else 0

    def _mix_quantity(self, product, amount):
        # Prefer the stock unit. Use a finer compatible unit for small per-plant recipes.
        digits = self.env["decimal.precision"].precision_get("Product Unit of Measure")
        base = product.uom_id
        other = self.env["uom.uom"].search([("category_id", "=", base.category_id.id),
                                            ("factor", ">", base.factor)], order="factor")
        best = None
        for unit in base | other:
            value = base._compute_quantity(amount, unit, round=False)
            rounded = float_round(float_round(value, precision_rounding=unit.rounding), precision_digits=digits)
            if rounded <= 0 or abs(rounded - float_round(rounded, precision_rounding=unit.rounding)) > 1e-8:
                continue
            error = abs(unit._compute_quantity(rounded, base, round=False) - amount)
            if error < 1e-10:
                return rounded, unit
            if best is None or error < best[0]:
                best = (error, rounded, unit)
        if best:
            return best[1], best[2]
        raise ValidationError(_("La receta no permite expresar la cantidad de %s con precisión. Revise la unidad o la cantidad base de la receta.") % product.display_name)

    def action_apply_substrate(self):
        self.ensure_one()
        if not self.env.user.has_group("step_nursery_operations.group_nursery_manager"):
            raise AccessError(_("Se requiere permiso de responsable de vivero para actualizar la receta."))
        self.check_access("write")
        if self.company_id != self.env.company:
            raise AccessError(_("Revise la empresa activa."))
        operation = self.mix_operation_id
        bom = operation.bom_id
        if (not operation or operation not in self.operation_ids or not bom.active or bom.type != "normal"
                or bom.company_id != self.company_id or not self.product_id
                or bom.product_tmpl_id != self.product_id.product_tmpl_id
                or (bom.product_id and bom.product_id != self.product_id)
                or (not bom.product_id and len(bom.product_tmpl_id.product_variant_ids) != 1)):
            raise ValidationError(_("Seleccione el producto y una etapa de su receta de fabricación en la empresa activa."))
        bom.check_access("write")
        self.env.cr.execute("SELECT id FROM mrp_bom WHERE id = %s FOR UPDATE", (bom.id,))
        bom.invalidate_recordset()
        if operation.step_nursery_output_product_id or self.search_count([
                ("id", "!=", self.id), ("operation_ids.bom_id", "=", bom.id)], limit=1):
            raise ValidationError(_("Use una receta propia del ciclo y una etapa sin producto intermedio."))
        if not self.mix_method or not self._tray_blend() or not self.cells_per_tray:
            raise ValidationError(_("Revise los litros por bandeja, contenido de los sacos y porcentajes de la mezcla."))
        if self.peat_bag_id.product_id == self.perlite_bag_id.product_id:
            raise ValidationError(_("Seleccione insumos distintos para turba y perlita."))
        trays = bom.product_uom_id._compute_quantity(bom.product_qty, self.env.ref("uom.product_uom_unit"), round=False)
        if self.quantity_basis == "plants":
            trays /= self.cells_per_tray
        commands = []
        _volume, (peat, perlite) = self._tray_blend()
        for role, bag, qty in (("peat", self.peat_bag_id, peat), ("perlite", self.perlite_bag_id, perlite)):
            product = bag.product_id
            if (not product.active or not product.is_storable or product.categ_id.step_nursery_consigned_seed
                    or product == self.product_id or product == self.tray_id
                    or (product.company_id and product.company_id != self.company_id)
                    or (bag.company_id and bag.company_id != self.company_id)):
                raise ValidationError(_("Verifique los insumos de inventario y la empresa de sus embalajes."))
            own = bom.bom_line_ids.filtered(lambda line: line.step_nursery_mix_role == role)
            if (bom.bom_line_ids - own).filtered(lambda line: line.product_id == product):
                raise ValidationError(_("Ya existe una línea para %s. Revísela antes de aplicar la mezcla.") % product.display_name)
            amount, unit = self._mix_quantity(product, qty * trays)
            values = {"product_id": product.id, "product_qty": amount, "product_uom_id": unit.id,
                      "operation_id": operation.id, "step_nursery_mix_role": role}
            if own:
                commands.append(Command.update(own.id, values))
            else:
                commands.append(Command.create(values))
        bom.write({"bom_line_ids": commands})
        return {"type": "ir.actions.act_window", "res_model": "mrp.bom", "res_id": bom.id,
                "views": [(False, "form")], "target": "current", "name": _("Receta de fabricación")}
