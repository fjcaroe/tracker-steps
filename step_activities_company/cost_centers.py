from odoo import fields, models


class ActivityCostCenters(models.Model):
    _inherit = 'step.tarja'

    step_tariff_cost_center_ids = fields.Many2many(related='pricelist_id.cost_ids')
