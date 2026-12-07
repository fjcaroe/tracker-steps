from odoo import _, fields, models
from odoo.exceptions import UserError


class StockPickingType(models.Model):
    _inherit = "stock.picking.type"

    mining_maintenance_dispatch = fields.Boolean(string="Salida de repuestos a mantención")
    mining_quarantine_receipt = fields.Boolean(string="Ingreso a cuarentena minera")


class StockPicking(models.Model):
    _inherit = "stock.picking"

    mining_maintenance_dispatch = fields.Boolean(related="picking_type_id.mining_maintenance_dispatch")
    mining_maintenance_request_id = fields.Many2one(
        "maintenance.request", string="Solicitud de mantención", check_company=True, index=True,
    )
    mining_quarantine_receipt = fields.Boolean(related="picking_type_id.mining_quarantine_receipt")
    mining_quarantine_reason = fields.Text(
        string="Motivo de cuarentena", help="Registre la discrepancia o condición observada en la recepción.",
    )

    def _action_done(self):
        for picking in self.filtered("mining_quarantine_receipt"):
            if not (picking.mining_quarantine_reason or "").strip():
                raise UserError(_("Registre el motivo de cuarentena antes de validar el ingreso."))
        for picking in self.filtered("mining_maintenance_dispatch"):
            picking._check_mining_dispatch()
        return super()._action_done()

    def _check_mining_dispatch(self):
        request = self.mining_maintenance_request_id.sudo()
        if not request or request.company_id != self.company_id or not request.equipment_id:
            raise UserError(_("Seleccione una solicitud de mantención de la misma compañía con un equipo asignado."))
        self._check_mining_quarantine_sources()

    def _check_mining_quarantine_sources(self):
        quarantine = self.env["stock.picking.type"].sudo().search([
            ("company_id", "=", self.company_id.id),
            ("mining_quarantine_receipt", "=", True),
        ]).default_location_dest_id
        moves = self.move_ids.filtered(lambda move: move.state != "cancel")
        sources = self.location_id | moves.location_id | moves.move_line_ids.location_id
        if quarantine and self.env["stock.location"].sudo().search_count([
            ("id", "in", sources.ids),
            ("id", "child_of", quarantine.ids),
        ], limit=1):
            raise UserError(_("El material en cuarentena no puede despacharse directamente a mantención."))


class MaintenanceRequest(models.Model):
    _inherit = "maintenance.request"

    mining_dispatch_ids = fields.One2many(
        "stock.picking", "mining_maintenance_request_id",
        string="Salidas de repuestos", groups="stock.group_stock_user",
    )
