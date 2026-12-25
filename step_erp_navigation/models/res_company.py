from odoo import fields, models


class ResCompany(models.Model):
    _inherit = "res.company"

    steps_erp_profile = fields.Selection(
        [("agriculture", "Agrícola"), ("greenhouse", "Invernadero"),
         ("export", "Exportadora y agrícola")],
        string="Portada ERP Steps",
        help="Seleccione la organización del menú de entrada de esta empresa.",
    )
