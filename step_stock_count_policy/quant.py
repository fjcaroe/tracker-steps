from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError


class StockQuant(models.Model):
    _inherit = "stock.quant"

    step_count_plan_id = fields.Many2one("step.stock.count.plan", string="Conteo programado",
                                        ondelete="restrict", copy=False, index=True)

    def _set_count_capture(self, plan):
        super().write({"step_count_plan_id": plan.id if plan else False})

    def _associate_count(self):
        plan_id = self.env.context.get("step_count_plan")
        plan = self.env["step.stock.count.plan"].browse(plan_id) if plan_id else False
        if plan:
            plan._lock_for_count()
            if any(quant.product_id != plan.product_id or quant.location_id != plan.location_id
                   or quant.company_id != plan.company_id for quant in self):
                raise UserError(_("Las existencias deben corresponder al producto y ubicación del conteo."))
        self._set_count_capture(plan)

    @api.model_create_multi
    def create(self, vals_list):
        if any("step_count_plan_id" in vals for vals in vals_list):
            raise AccessError(_("Registre las cantidades desde el conteo programado."))
        quants = super().create(vals_list)
        if self.env.context.get("step_count_plan"):
            quants.filtered("inventory_quantity_set")._associate_count()
        return quants

    def write(self, vals):
        if "step_count_plan_id" in vals:
            raise AccessError(_("Registre las cantidades desde el conteo programado."))
        capturing = "inventory_quantity" in vals and self.env.context.get("inventory_mode")
        if capturing and vals.get("inventory_quantity_set") is not False:
            self._associate_count()
        result = super().write(vals)
        if capturing and vals.get("inventory_quantity_set") is False:
            self._set_count_capture(False)
        return result

    def _apply_inventory(self):
        plan_id = self.env.context.get("step_count_plan")
        if plan_id:
            if not self.env.user.has_group("stock.group_stock_manager"):
                raise AccessError(_("Solo un responsable de Inventario puede validar el conteo."))
            plan = self.env["step.stock.count.plan"].browse(plan_id)
            plan._check_full_inventory(self)
            result = super()._apply_inventory()
            plan._record_validation()
            return result
        if any(quant.step_count_plan_id for quant in self):
            raise UserError(_("Abra el conteo programado para validar las cantidades."))
        return super()._apply_inventory()

    def _get_inventory_move_values(self, *args, **kwargs):
        vals = super()._get_inventory_move_values(*args, **kwargs)
        if self.step_count_plan_id and self.env.context.get("step_count_plan") == self.step_count_plan_id.id:
            vals["step_count_plan_id"] = self.step_count_plan_id.id
        return vals


class StockMove(models.Model):
    _inherit = "stock.move"

    step_count_plan_id = fields.Many2one("step.stock.count.plan", string="Conteo programado",
                                        check_company=True, readonly=True, ondelete="restrict", copy=False)
