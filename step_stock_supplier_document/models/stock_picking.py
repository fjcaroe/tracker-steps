from odoo import fields, models


class StockPicking(models.Model):
    _inherit = "stock.picking"

    step_supplier_document = fields.Char(
        string="Documento proveedor",
        copy=False,
        help="Número de la guía o factura entregada por el proveedor para esta operación de bodega.",
    )
