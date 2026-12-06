from odoo import _, fields, models
from odoo.exceptions import UserError


class StockPickingType(models.Model):
    _inherit = "stock.picking.type"

    mining_maintenance_dispatch = fields.Boolean(string="Salida de repuestos a mantención")


class StockPicking(models.Model):
    _inherit = "stock.picking"

    mining_maintenance_dispatch = fields.Boolean(related="picking_type_id.mining_maintenance_dispatch")
    mining_maintenance_request_id = fields.Many2one(
        "maintenance.request", string="Solicitud de mantención", check_company=True,
    )

    def _action_done(self):
        for picking in self.filtered("mining_maintenance_dispatch"):
            request = picking.mining_maintenance_request_id.sudo()
            if not request or request.company_id != picking.company_id or not request.equipment_id:
                raise UserError(_("Seleccione una solicitud de mantención de la misma compañía con un equipo asignado."))
        return super()._action_done()
