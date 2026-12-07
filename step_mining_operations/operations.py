from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError


class StockPickingType(models.Model):
    _inherit = "stock.picking.type"

    mining_ppe = fields.Boolean(string="Entrega de EPP minero")

    @api.constrains("mining_ppe", "code")
    def _check_mining_ppe_code(self):
        if any(record.mining_ppe and record.code != "outgoing" for record in self):
            raise ValidationError(_("La entrega de EPP debe ser una operaciÃ³n de salida."))


class ProductTemplate(models.Model):
    _inherit = "product.template"

    mining_ppe = fields.Boolean(string="EPP minero")


class StockPicking(models.Model):
    _inherit = "stock.picking"

    mining_ppe = fields.Boolean(related="picking_type_id.mining_ppe")
    mining_ppe_employee_id = fields.Many2one(
        "hr.employee", string="Trabajador que recibe", check_company=True, index="btree_not_null",
    )
    mining_ppe_reason = fields.Selection(
        [("initial", "Primera entrega"), ("renewal", "RenovaciÃ³n"), ("replacement", "ReposiciÃ³n")],
        string="Motivo de entrega",
    )

    @api.model
    def action_mining_ppe_deliveries(self):
        self.check_access("read")
        action = self.env["ir.actions.actions"]._for_xml_id("step_mining_operations.action_ppe_records")
        operation_types = self.env["stock.picking.type"].search([
            ("mining_ppe", "=", True), ("company_id", "=", self.env.company.id),
        ], limit=2)
        if len(operation_types) == 1:
            action["context"] = {"default_picking_type_id": operation_types.id}
        return action

    def _action_done(self):
        for picking in self.filtered("mining_ppe"):
            if not picking.mining_ppe_employee_id.active or not picking.mining_ppe_reason:
                raise UserError(_("Indique el trabajador activo y el motivo de entrega de EPP."))
            if picking.location_id.usage != "internal" or picking.location_dest_id.usage != "customer":
                raise UserError(_("La entrega de EPP debe salir de bodega hacia el destinatario."))
            moves = picking.move_ids.filtered(lambda move: move.state != "cancel")
            if not moves or any(not move.product_id.mining_ppe or not move.product_id.is_storable for move in moves):
                raise UserError(_("Use Ãºnicamente productos almacenables marcados como EPP minero."))
        return super()._action_done()


class ResUsers(models.Model):
    _inherit = "res.users"

    @api.model
    def get_step_labor_dashboard(self, days=0):
        data = super().get_step_labor_dashboard(days=days)
        if self.env.user.has_group("stock.group_stock_user"):
            domain = [("picking_type_id.mining_ppe", "=", True), ("state", "=", "done")]
            if data["period_days"]:
                cutoff = fields.Datetime.subtract(fields.Datetime.now(), days=data["period_days"])
                domain.append(("date_done", ">=", cutoff))
            data["mining_ppe"] = {"total": self.env["stock.picking"].search_count(domain)}
        return data
