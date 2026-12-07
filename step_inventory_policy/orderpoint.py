from odoo import fields, models


class StockWarehouseOrderpoint(models.Model):
    _inherit = "stock.warehouse.orderpoint"

    step_inventory_criticality = fields.Selection(
        [("critical", "Crítica"), ("essential", "Esencial"), ("standard", "Estándar")],
        string="Criticidad",
        help="Prioridad operativa del producto en esta ubicación. Se usa para revisar "
             "la reposición y no modifica las cantidades ni el modo de abastecimiento.",
    )
