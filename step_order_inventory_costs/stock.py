from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError


ORDER_FIELDS = {
    'BPACONS': 'step_consumption_bpa_id',
    'CON-AGR': 'step_consumption_activity_id',
    'MQCONS': 'step_consumption_machinery_id',
    'CON-MQ': 'step_consumption_machinery_id',
    'CON-COS': 'step_consumption_harvest_id',
}
CONSUMPTION_FIELDS = frozenset(ORDER_FIELDS.values())


class StockPicking(models.Model):
    _inherit = 'stock.picking'

    step_consumption_order_field = fields.Char(compute='_compute_consumption_order_field', recursive=True)
    step_consumption_bpa_id = fields.Many2one(
        'step.agriculture.application', 'OT de BPA', index=True, check_company=True, ondelete='restrict',
    )
    step_consumption_activity_id = fields.Many2one(
        'step.tarja', 'OT de actividades', index=True, check_company=True, ondelete='restrict',
    )
    step_consumption_machinery_id = fields.Many2one(
        'step.hrs.machinery', 'OT de maquinaria', index=True, check_company=True, ondelete='restrict',
    )
    step_consumption_harvest_id = fields.Many2one(
        'step.cosecha.registry', 'OT de cosecha', index=True, check_company=True, ondelete='restrict',
    )

    @api.depends('picking_type_id.sequence_code', 'picking_type_id.code', 'return_id.step_consumption_order_field')
    def _compute_consumption_order_field(self):
        for picking in self:
            if picking.return_id:
                picking.step_consumption_order_field = picking.return_id.step_consumption_order_field
            else:
                picking.step_consumption_order_field = (
                    ORDER_FIELDS.get(picking.picking_type_id.sequence_code) if picking.picking_type_id.code == 'internal'
                    else False
                )

    @api.constrains(*sorted(CONSUMPTION_FIELDS), 'picking_type_id', 'company_id', 'return_id')
    def _check_step_consumption_order(self):
        for picking in self:
            linked = [name for name in CONSUMPTION_FIELDS if picking[name]]
            if not linked:
                continue
            if linked != [picking.step_consumption_order_field]:
                raise ValidationError(_('La OT debe corresponder al tipo de operación de consumo.'))
            order = picking[linked[0]]
            order.check_access('read')
            if order.company_id != picking.company_id:
                raise ValidationError(_('Seleccione una OT de la misma empresa del traslado.'))
            if picking.return_id and picking.return_id[linked[0]] != order:
                raise ValidationError(_('La devolución debe conservar la OT del traslado original.'))

    def write(self, vals):
        protected = (CONSUMPTION_FIELDS | {'picking_type_id', 'company_id', 'return_id'}) & vals.keys()
        if protected:
            for picking in self.filtered(lambda row: row.state == 'done' and any(
                    row[field] for field in CONSUMPTION_FIELDS)):
                if any(vals[name] != picking[name].id for name in protected):
                    raise UserError(_('Conserve la OT y el tipo de operación del consumo realizado.'))
        return super().write(vals)

    def _action_done(self):
        for picking in self:
            field = picking.step_consumption_order_field
            if not field:
                continue
            active_moves = picking.move_ids.filtered(lambda move: move.state not in ('cancel', 'done'))
            if picking.return_id:
                if any(move.origin_returned_move_id.picking_id != picking.return_id for move in active_moves):
                    raise UserError(_('Devuelva las líneas desde el traslado de consumo original.'))
                prior = picking.return_id[field]
                if prior and not picking[field]:
                    picking[field] = prior
                if picking[field] and picking[field] != prior:
                    raise UserError(_('La devolución debe conservar la OT del traslado original.'))
                continue
            order = picking[field] or picking._step_legacy_consumption_order(field)
            if not order:
                raise UserError(_('Seleccione la OT correspondiente antes de validar el consumo.'))
            if not picking[field]:
                picking[field] = order
            if any(move.location_id.usage != 'internal' or move.location_dest_id.usage != 'production'
                   for move in active_moves):
                raise UserError(_('El consumo exige un origen interno y un destino de producción.'))
            if any(not move.product_id.is_storable for move in active_moves):
                raise UserError(_('Use productos con seguimiento de inventario para registrar un consumo valorizado.'))
            if not picking.env.context.get('validate_analytic'):
                for move in active_moves:
                    if move._need_validate_distribution():
                        move.with_context(validate_analytic=True)._validate_distribution(
                            product=move.product_id.id, picking_type=picking.picking_type_id.id,
                            business_domain='stock_move', company_id=picking.company_id.id,
                        )
        return super()._action_done()

    def _step_legacy_consumption_order(self, field):
        self.ensure_one()
        if field == 'step_consumption_bpa_id':
            return self.env['step.agriculture.application'].search([
                ('inventory_picking_id', '=', self.id), ('company_id', '=', self.company_id.id),
            ], limit=1)
        if field == 'step_consumption_machinery_id' and 'step_hrs_machinery_line_id' in self.env['stock.move']._fields:
            usages = self.move_ids.step_hrs_machinery_line_id.machinery_id
            return usages if len(usages) == 1 else self.env['step.hrs.machinery']
        return False

    def _step_consumption_valuation(self):
        moves = self.filtered(lambda picking: picking.state == 'done').move_ids.filtered(
            lambda move: move.state == 'done'
        )
        # Existing returns can predate the picking-level OT relation. Native
        # origin links also identify those moves, and unions count each once.
        returned = moves.returned_move_ids.filtered(lambda move: move.state == 'done')
        return -sum((moves | returned).stock_valuation_layer_ids.mapped('value'))
