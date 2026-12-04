# Copyright 2023 Quartile Limited
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import models


class StockPicking(models.Model):
    _inherit = "stock.picking"

    def button_validate(self):
        limited = self.env["ir.config_parameter"].sudo().get_param("stock_analytic.limit_validation_to_opt_in")
        if limited != "1":
            self = self.with_context(validate_analytic=True)
        return super().button_validate()
