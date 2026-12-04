from odoo import api, fields, models


def amount(order, pickings):
    company = order.company_id
    return company.currency_id.round(pickings.filtered(lambda row: row.company_id == company)
                                     ._step_consumption_valuation())


class BpaOrder(models.Model):
    _inherit = 'step.agriculture.application'

    step_consumption_ids = fields.One2many('stock.picking', 'step_consumption_bpa_id', string='Consumos de inventario')
    step_inventory_consumption_cost = fields.Monetary('Consumo valorizado', compute='_compute_inventory_consumption')

    @api.depends('step_consumption_ids.state', 'step_consumption_ids.move_ids.stock_valuation_layer_ids.value',
                 'inventory_picking_id.state', 'inventory_picking_id.move_ids.stock_valuation_layer_ids.value')
    def _compute_inventory_consumption(self):
        for order in self:
            pickings = order.sudo().step_consumption_ids | order.sudo().inventory_picking_id
            order.step_inventory_consumption_cost = amount(order, pickings)

    def action_generate_inventory_move(self):
        result = super().action_generate_inventory_move()
        if self.inventory_picking_id.state != 'done' and not self.inventory_picking_id.step_consumption_bpa_id:
            self.inventory_picking_id.step_consumption_bpa_id = self
        return result


class ActivityOrder(models.Model):
    _inherit = 'step.tarja'

    step_consumption_ids = fields.One2many('stock.picking', 'step_consumption_activity_id', string='Consumos de inventario')
    step_consumption_currency_id = fields.Many2one(related='company_id.currency_id')
    step_inventory_consumption_cost = fields.Monetary(
        'Consumo valorizado', currency_field='step_consumption_currency_id', compute='_compute_inventory_consumption',
    )

    @api.depends('step_consumption_ids.state', 'step_consumption_ids.move_ids.stock_valuation_layer_ids.value')
    def _compute_inventory_consumption(self):
        for order in self:
            order.step_inventory_consumption_cost = amount(order, order.sudo().step_consumption_ids)


class MachineryOrder(models.Model):
    _inherit = 'step.hrs.machinery'

    step_consumption_ids = fields.One2many('stock.picking', 'step_consumption_machinery_id', string='Consumos de inventario')
    step_inventory_consumption_cost = fields.Monetary('Consumo valorizado', compute='_compute_inventory_consumption')

    @api.depends('step_consumption_ids.state', 'step_consumption_ids.move_ids.stock_valuation_layer_ids.value')
    def _compute_inventory_consumption(self):
        for order in self:
            pickings = order.sudo().step_consumption_ids
            if 'inventory_picking_id' in self._fields:
                pickings |= order.sudo().inventory_picking_id
            order.step_inventory_consumption_cost = amount(order, pickings)


class HarvestOrder(models.Model):
    _inherit = 'step.cosecha.registry'

    step_consumption_ids = fields.One2many('stock.picking', 'step_consumption_harvest_id', string='Consumos de inventario')
    step_inventory_consumption_cost = fields.Monetary(
        'Consumo valorizado', currency_field='harvest_company_currency_id', store=True,
        compute='_compute_inventory_consumption',
    )

    @api.depends('step_consumption_ids.state', 'step_consumption_ids.move_ids.state',
                 'step_consumption_ids.move_ids.stock_valuation_layer_ids.value',
                 'step_consumption_ids.move_ids.returned_move_ids.state',
                 'step_consumption_ids.move_ids.returned_move_ids.stock_valuation_layer_ids.value',
                 'company_id.currency_id.rounding')
    def _compute_inventory_consumption(self):
        for order in self:
            order.step_inventory_consumption_cost = amount(order, order.step_consumption_ids)

    @api.depends('step_inventory_consumption_cost')
    def _compute_harvest_cost_base(self):
        super()._compute_harvest_cost_base()
        for order in self:
            order.harvest_cost_base = order.harvest_company_currency_id.round(
                order.harvest_cost_base + order.step_inventory_consumption_cost
            )
