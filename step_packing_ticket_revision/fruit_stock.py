"""Historical fruit balance on the native packages and their stock quants."""
from collections import defaultdict

from odoo import api, fields, models, _
from odoo.exceptions import UserError, ValidationError
from odoo.osv import expression


SPLIT_ORIGIN = object()
CLOSED_STATES = ('closed', 'costed', 'accounted')


class Package(models.Model):
    _inherit = 'stock.quant.package'

    step_stock_split_parent_id = fields.Many2one(
        'stock.quant.package', string='Tarja original de la división',
        index=True, copy=False, readonly=True, ondelete='restrict',
    )
    step_stock_split_child_ids = fields.One2many(
        'stock.quant.package', 'step_stock_split_parent_id', readonly=True,
    )
    step_stock_report_company_id = fields.Many2one(
        'res.company', string='Compañía', compute='_compute_stock_report_company', compute_sudo=True,
        search='_search_stock_report_company',
    )
    step_stock_original_qty = fields.Float(string='Cantidad', compute='_compute_fruit_stock', digits='Product Unit of Measure')
    step_stock_processed_qty = fields.Float(string='Cantidad procesada', compute='_compute_fruit_stock', digits='Product Unit of Measure')
    step_stock_repacked_qty = fields.Float(string='Cantidad repaletizada', compute='_compute_fruit_stock', digits='Product Unit of Measure')
    step_stock_dispatched_qty = fields.Float(string='Cantidad despachada', compute='_compute_fruit_stock', digits='Product Unit of Measure')
    step_stock_available_qty = fields.Float(string='Cantidad disponible', compute='_compute_fruit_stock', digits='Product Unit of Measure', recursive=True)
    step_stock_reserved_qty = fields.Float(string='Cantidad reservada', compute='_compute_fruit_stock', digits='Product Unit of Measure')
    step_stock_uom_id = fields.Many2one('uom.uom', string='Unidad de medida', compute='_compute_fruit_stock')
    step_stock_product_ids = fields.Many2many('product.product', string='Producto', compute='_compute_fruit_stock', search='_search_stock_product')
    step_stock_lot_ids = fields.Many2many('stock.lot', string='Número de serie/lote', compute='_compute_fruit_stock')
    step_stock_owner_ids = fields.Many2many('res.partner', string='Propietario', compute='_compute_fruit_stock')
    step_stock_location_ids = fields.Many2many('stock.location', string='Ubicación del saldo', compute='_compute_fruit_stock')
    step_stock_balance_ids = fields.Many2many('stock.quant.package', 'stock_fruit_balance_report_rel', 'root_id', 'balance_id',
                                               string='Folios físicos del saldo', compute='_compute_fruit_stock')
    step_stock_processed_tag_ids = fields.Many2many('stock.quant.package', 'stock_fruit_process_report_rel', 'root_id', 'tag_id',
                                                     string='Procesos de Packing', compute='_compute_fruit_stock')
    step_stock_process_ot_id = fields.Many2one('step.packing.production', string='OT de Packing', compute='_compute_stock_process_ot')

    @api.model_create_multi
    def create(self, vals_list):
        if self.env.context.get('_stock_split_origin') is not SPLIT_ORIGIN and (
            self.env.context.get('default_step_stock_split_parent_id')
            or any('step_stock_split_parent_id' in vals or 'step_stock_split_child_ids' in vals
                   for vals in vals_list)
        ):
            raise UserError(_('La trazabilidad de la división se registra desde la OT.'))
        return super().create(vals_list)

    def write(self, vals):
        if self.env.context.get('_stock_split_origin') is not SPLIT_ORIGIN and (
            {'step_stock_split_parent_id', 'step_stock_split_child_ids'} & vals.keys()
        ):
            raise UserError(_('La trazabilidad de la división se registra desde la OT.'))
        return super().write(vals)

    @api.depends('company_id', 'step_process_reception_id.company_id', 'step_packing_production_id.company_id')
    def _compute_stock_report_company(self):
        for tag in self:
            tag.step_stock_report_company_id = (tag.company_id or tag.step_process_reception_id.company_id
                                                or tag.step_packing_production_id.company_id)

    @api.model
    def _search_stock_report_company(self, operator, value):
        return expression.OR([
            [('company_id', '!=', False), ('company_id', operator, value)],
            [('company_id', '=', False), ('step_process_reception_id.company_id', '!=', False),
             ('step_process_reception_id.company_id', operator, value)],
            [('company_id', '=', False), ('step_process_reception_id.company_id', '=', False),
             ('step_packing_production_id.company_id', operator, value)],
        ])

    def _stock_report_leaves(self):
        self.ensure_one()
        leaves = self
        while leaves.step_stock_split_child_ids:
            parents = leaves.filtered('step_stock_split_child_ids')
            leaves = (leaves - parents) | parents.step_stock_split_child_ids
        return leaves

    def _stock_report_amounts(self, quant_field, use_kilos):
        self.ensure_one()
        quants = self.quant_ids.filtered(lambda quant: quant.location_id.usage == 'internal'
                                                        and quant.company_id == self.step_stock_report_company_id)
        if not use_kilos:
            return sum(quants.mapped(quant_field))
        # A mixed-unit pallet is shown in kilos so boxes and kg are never added.
        amounts = defaultdict(lambda: [0.0, 0.0])
        for line in self.step_tag_line_ids:
            key = (line.product_id.id, line.lot_id.id)
            amounts[key][0] += line.quantity
            amounts[key][1] += line.kilos
        return sum(quant[quant_field] * amounts[quant.product_id.id, quant.lot_id.id][1]
                   / amounts[quant.product_id.id, quant.lot_id.id][0]
                   for quant in quants if amounts[quant.product_id.id, quant.lot_id.id][0])

    @api.model
    def _search_stock_product(self, operator, value):
        return [('step_tag_line_ids.product_id', operator, value)]

    @api.depends('step_tag_state')
    def _compute_stock_process_ot(self):
        orders = self.env['step.packing.production'].search([
            ('state', 'in', CLOSED_STATES), ('step_packing_input_tag_ids', 'in', self.ids),
        ])
        order_by_tag = {}
        for order in orders:
            for tag in order.step_packing_input_tag_ids & self:
                order_by_tag[tag.id] = order
        for tag in self:
            tag.step_stock_process_ot_id = order_by_tag.get(tag.id, False)

    @api.depends('step_stock_report_company_id', 'step_tag_state', 'step_tag_line_ids.quantity', 'step_tag_line_ids.kilos',
                 'step_tag_line_ids.product_id', 'step_tag_line_ids.lot_id',
                 'quant_ids.quantity', 'quant_ids.reserved_quantity', 'quant_ids.location_id',
                 'quant_ids.owner_id', 'step_stock_split_child_ids.step_stock_available_qty')
    def _compute_fruit_stock(self):
        kg = self.env.ref('uom.product_uom_kgm')
        for tag in self:
            company = tag.step_stock_report_company_id
            if not company or company not in self.env.companies:
                tag.step_stock_original_qty = tag.step_stock_processed_qty = tag.step_stock_repacked_qty = 0
                tag.step_stock_dispatched_qty = tag.step_stock_available_qty = tag.step_stock_reserved_qty = 0
                tag.step_stock_uom_id = tag.step_stock_product_ids = tag.step_stock_lot_ids = False
                tag.step_stock_owner_ids = tag.step_stock_location_ids = tag.step_stock_balance_ids = False
                tag.step_stock_processed_tag_ids = False
                continue
            original = tag.step_tag_line_ids
            units = original.product_id.uom_id
            use_kilos = len(units) > 1
            tag.step_stock_uom_id = kg if use_kilos else units
            amount_field = 'kilos' if use_kilos else 'quantity'
            tag.step_stock_original_qty = sum(original.mapped(amount_field))
            tag.step_stock_product_ids = original.product_id
            tag.step_stock_lot_ids = original.lot_id
            leaves = tag._stock_report_leaves()
            live = leaves.quant_ids.filtered(lambda quant: quant.location_id.usage == 'internal'
                                                and quant.company_id == company and quant.quantity > 0)
            owners = live.owner_id
            if not live and tag.id:
                # Preserve the owner recorded in actual inventory history
                # for packages whose quants have already disappeared.
                movement = self.env['stock.move.line'].search([
                    ('state', '=', 'done'), ('company_id', '=', company.id),
                    '|', ('package_id', 'in', leaves.ids), ('result_package_id', 'in', leaves.ids),
                ], order='id desc', limit=1)
                owners = movement.owner_id
            tag.step_stock_owner_ids = owners
            tag.step_stock_location_ids = live.location_id
            tag.step_stock_balance_ids = live.package_id
            tag.step_stock_processed_tag_ids = leaves.filtered('step_stock_process_ot_id')
            processed = repacked = dispatched = available = reserved = 0.0
            for leaf in leaves:
                remaining = leaf._stock_report_amounts('quantity', use_kilos)
                reserved += leaf._stock_report_amounts('reserved_quantity', use_kilos)
                available += remaining
                outflow = sum(leaf.step_tag_line_ids.mapped(amount_field)) - remaining
                if leaf.step_stock_process_ot_id or leaf.step_tag_state == 'processed':
                    processed += outflow
                elif leaf.step_tag_state == 'repalletized':
                    repacked += outflow
                else:
                    dispatched += outflow
            tag.step_stock_processed_qty = processed
            tag.step_stock_repacked_qty = repacked
            tag.step_stock_dispatched_qty = dispatched
            tag.step_stock_available_qty = available
            tag.step_stock_reserved_qty = reserved


class TagSplit(models.TransientModel):
    _inherit = 'step.packing.tag.split'

    def action_split(self):
        self.ensure_one()
        source = self.source_id
        with self.env.cr.savepoint():
            result = super().action_split()
            children = self.env['stock.quant.package'].search([
                ('company_id', '=', self.production_id.company_id.id),
                ('step_tag_line_ids.source_package_id', '=', source.id),
                ('name', 'in', [f'{source.name}-1', f'{source.name}-2']),
            ])
            if len(children) != 2:
                raise ValidationError(_('No se pudieron identificar las dos partes de la división.'))
            children.with_context(_stock_split_origin=SPLIT_ORIGIN).write({
                'step_stock_split_parent_id': source.id,
            })
        return result
