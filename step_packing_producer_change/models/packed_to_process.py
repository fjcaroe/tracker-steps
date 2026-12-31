from markupsafe import Markup
from odoo import Command, api, fields, models, _
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tools.float_utils import float_compare
from odoo.tools.misc import clean_context
from odoo.addons.step_producer_advances.claims import lock_companies


_CONVERT = object()


class Picking(models.Model):
    _inherit = 'stock.picking'

    step_packed_conversion_of_id = fields.Many2one(
        'stock.picking', string='Recepción embalada de origen', readonly=True, copy=False, index=True,
        ondelete='restrict')
    step_packed_conversion_ids = fields.One2many(
        'stock.picking', 'step_packed_conversion_of_id', string='Ingresos a proceso', readonly=True)
    step_packed_conversion_move_ids = fields.One2many(
        'stock.move', 'step_packed_conversion_receipt_id', string='Salida de fruta embalada', readonly=True)

    step_packed_conversion_count = fields.Integer(compute='_compute_packed_conversion_count')

    @api.depends('step_packed_conversion_ids')
    def _compute_packed_conversion_count(self):
        for picking in self:
            picking.step_packed_conversion_count = len(picking.step_packed_conversion_ids)

    def action_step_view_packed_conversions(self):
        self.ensure_one()
        self.check_access('read')
        return {'type': 'ir.actions.act_window', 'name': _('Ingresos a proceso'),
                'res_model': 'stock.picking', 'view_mode': 'list,form',
                'domain': [('id', 'in', self.step_packed_conversion_ids.ids)], 'context': {'create': False}}

    @api.model_create_multi
    def create(self, vals_list):
        if (self.env.context.get('_packed_conversion') is not _CONVERT
                and (self.env.context.get('default_step_packed_conversion_of_id')
                     or any(vals.get('step_packed_conversion_of_id') for vals in vals_list))):
            raise AccessError(_('Use Cambiar a fruta a proceso en la recepción embalada.'))
        return super().create(vals_list)

    def write(self, vals):
        if 'step_packed_conversion_of_id' in vals and self.env.context.get('_packed_conversion') is not _CONVERT:
            raise AccessError(_('Se conserva la recepción embalada de origen.'))
        return super().write(vals)

    def _step_set_conversion_receipt_dates(self, scheduled, effective):
        self.ensure_one()
        self.check_access('write')
        original = self.step_packed_conversion_of_id
        if (self.env.context.get('_packed_conversion') is not _CONVERT
                or not original or self.state != 'done' or self.step_fruit_reception_kind != 'process'
                or original.company_id != self.company_id):
            raise AccessError(_('Las fechas corresponden al ingreso convertido de fruta embalada.'))
        if not scheduled or not effective:
            raise ValidationError(_('La recepción de origen debe identificar ambas fechas.'))
        # The native scheduled-date inverse propagates to stock moves, and the
        # native completion sets date_done to now. The receipt dates describe
        # the original fruit arrival, while the movements retain conversion time.
        self.flush_recordset(['scheduled_date', 'date_done', 'write_uid', 'write_date'])
        self.env.cr.execute('''
            UPDATE stock_picking SET scheduled_date=%s, date_done=%s, write_uid=%s, write_date=%s
            WHERE id=%s AND step_packed_conversion_of_id=%s AND state='done'
        ''', [scheduled, effective, self.env.uid, fields.Datetime.now(), self.id, original.id])
        if self.env.cr.rowcount != 1:
            raise UserError(_('El ingreso convertido cambió durante la operación.'))
        self.invalidate_recordset(['scheduled_date', 'date_done', 'write_uid', 'write_date'], flush=False)
        self.modified(['scheduled_date', 'date_done'])

    def _check_fruit_reversal(self):
        super()._check_fruit_reversal()
        if self.step_packed_conversion_of_id:
            raise UserError(_('Este ingreso es una conversión de fruta embalada. Conserve su historial de salida y entrada.'))

    def _step_check_received_producer_access(self):
        super()._step_check_received_producer_access()
        if self.step_packed_conversion_of_id:
            raise UserError(_('La conversión conserva el productor de la compra original.'))

    def action_step_convert_packed(self):
        self._check_packed_correction()
        rows = self.fruit_tag_line_ids.filtered(
            lambda row: row.package_id.step_tag_kind == 'E' and row.package_id.step_tag_state == 'validated')
        if not rows:
            raise UserError(_('No quedan tarjas E validadas para convertir.'))
        wizard = self.env['step.packed.to.process'].create({
            'picking_id': self.id,
            'line_ids': [Command.create({'receipt_line_id': row.id, 'boxes': row.box_count}) for row in rows],
        })
        return {'type': 'ir.actions.act_window', 'name': _('Cambiar a fruta a proceso'),
                'res_model': wizard._name, 'res_id': wizard.id, 'view_mode': 'form', 'target': 'new'}


class StockMove(models.Model):
    _inherit = 'stock.move'

    step_packed_conversion_receipt_id = fields.Many2one(
        'stock.picking', string='Ingreso a proceso de la conversión', readonly=True, copy=False, index=True,
        ondelete='restrict')

    @api.model_create_multi
    def create(self, vals_list):
        if (self.env.context.get('_packed_conversion') is not _CONVERT
                and (self.env.context.get('default_step_packed_conversion_receipt_id')
                     or any(vals.get('step_packed_conversion_receipt_id') for vals in vals_list))):
            raise AccessError(_('Use Cambiar a fruta a proceso en la recepción embalada.'))
        return super().create(vals_list)

    def write(self, vals):
        if 'step_packed_conversion_receipt_id' in vals and self.env.context.get('_packed_conversion') is not _CONVERT:
            raise AccessError(_('Se conserva el historial de conversión a proceso.'))
        return super().write(vals)


class PackedToProcess(models.TransientModel):
    _name = 'step.packed.to.process'
    _description = 'Cambiar fruta embalada a fruta a proceso'

    picking_id = fields.Many2one('stock.picking', required=True, readonly=True)
    company_id = fields.Many2one(related='picking_id.company_id')
    species_id = fields.Many2one(related='picking_id.fruit_species_id')
    product_id = fields.Many2one('product.product', string='Producto a proceso')
    packaging_id = fields.Many2one('product.packaging', string='Embalaje de granel')
    line_ids = fields.One2many('step.packed.to.process.line', 'wizard_id', string='Tarjas')
    reason = fields.Char(string='Motivo')

    def _lock_sources(self, tags):
        lock_companies(self.company_id)
        self.env.cr.execute('SELECT id FROM stock_picking WHERE id=%s FOR UPDATE', [self.picking_id.id])
        self.env.cr.execute('SELECT id FROM stock_quant_package WHERE id=ANY(%s) ORDER BY id FOR UPDATE', [tags.ids])
        self.env.cr.execute('SELECT id FROM stock_quant WHERE package_id=ANY(%s) ORDER BY id FOR UPDATE', [tags.ids])
        self.env.invalidate_all()
        self.picking_id._check_packed_correction()

    def _check_product(self):
        product, packaging = self.product_id, self.packaging_id
        product.check_access('read')
        packaging.check_access('read')
        kg = self.env.ref('uom.product_uom_kgm')
        if (not product.active or not product.is_storable or product.tracking == 'serial'
                or product.uom_id.category_id != kg.category_id
                or product.step_export_species_id != self.species_id
                or packaging.product_id != product or packaging.qty <= 0
                or packaging.step_packaging_group != 'harvest'
                or any(company not in self.company_id.parent_ids for company in product.company_id | packaging.company_id)):
            raise ValidationError(_('Seleccione un producto de la especie, en unidad de peso, y su embalaje de cosecha/granel.'))

    def _check_sources(self, lines):
        receipt = self.picking_id
        rows = lines.receipt_line_id
        tags = rows.package_id
        if (not lines or len(lines) != len(rows) or len(rows) != len(tags)
                or rows.picking_id != receipt or receipt.return_ids or receipt.backorder_id or receipt.backorder_ids
                or not (self.reason or '').strip()):
            raise ValidationError(_('Seleccione tarjas únicas de la recepción vigente y registre el motivo.'))
        for records in (rows, tags, tags.step_tag_line_ids):
            records.check_access('read')
        tags.check_access('write')
        if (tags.step_packing_production_id or tags.step_export_shipment_ids or tags.step_guide_ids or tags.step_invoice_ids
                or self.env['step.packing.production'].sudo().search_count([
                    '|', ('step_packing_input_tag_ids', 'in', tags.ids), ('step_packing_output_tag_ids', 'in', tags.ids)], limit=1)
                or self.env['step.packing.repack.line'].sudo().search_count([
                    '|', ('source_package_id', 'in', tags.ids), ('target_package_id', 'in', tags.ids)], limit=1)
                or self.env['step.fruit.package.line'].sudo().search_count([('source_package_id', 'in', tags.ids)], limit=1)):
            raise UserError(_('Una de las tarjas ya se utilizó en Packing, repaletizado, despacho o conversión.'))
        history = self.env['stock.move.line'].sudo().search([
            ('state', '!=', 'cancel'), '|', ('package_id', 'in', tags.ids), ('result_package_id', 'in', tags.ids)])
        plans = []
        for line in lines:
            row, tag = line.receipt_line_id, line.receipt_line_id.package_id
            detail = tag.step_tag_line_ids
            stock = tag.quant_ids.filtered(lambda quant: quant.quantity or quant.reserved_quantity)
            moves = history.filtered(lambda move: tag in (move.package_id | move.result_package_id))
            original = moves.filtered(lambda move: move.picking_id == receipt and move.result_package_id == tag
                                      and move.state == 'done')
            if (tag.step_tag_kind != 'E' or tag.step_tag_state != 'validated' or tag.company_id != self.company_id
                    or tag.name != row.tag_number or len(detail) != 1 or len(stock) != 1
                    or not original or any(move.move_id.step_receipt_correction_line_id != row
                                           for move in moves - original)
                    or stock.product_id != row.product_id or detail.product_id != row.product_id
                    or row.stock_lot_id and stock.lot_id != row.stock_lot_id
                    or detail.lot_id and stock.lot_id != detail.lot_id
                    or stock.location_id != receipt.location_dest_id or stock.reserved_quantity
                    or stock.owner_id and stock.owner_id not in (detail.producer_id | self.company_id.partner_id)
                    or stock.quantity <= 0 or float_compare(stock.quantity, detail.quantity,
                                                             precision_rounding=row.product_id.uom_id.rounding)
                    or float_compare(row.kilos, detail.kilos, precision_digits=2)
                    or detail.producer_id != tag.step_producer_id
                    or row.kilos <= 0 or line.boxes <= 0
                    or float_compare(line.boxes, round(line.boxes), precision_digits=6)):
                raise UserError(_('La tarja %s debe conservar stock completo, sin reservas ni uso posterior, y tener envases positivos.') % tag.name)
            plans.append((line, row, tag, detail, stock))
        return plans

    def _receipt_values(self, plans, virtual):
        original = self.picking_id
        values = {key: original[key].id for key in (
            'partner_id', 'company_id', 'picking_type_id', 'fruit_fundo_id', 'fruit_species_id',
            'fruit_variety_id', 'fruit_category_id', 'fruit_season_id', 'step_receiving_packing_id',
        ) if key in original._fields}
        values.update({key: original[key] for key in (
            'fruit_guide_number', 'step_fruit_guide_date', 'fruit_harvest_date', 'scheduled_date',
            'step_fruit_type', 'fruit_type', 'step_fruit_cost_center',
        )})
        values.update({
            'origin': original.name, 'step_packed_conversion_of_id': original.id,
            'step_fruit_reception_kind': 'process', 'location_id': virtual.id,
            'location_dest_id': original.location_dest_id.id, 'step_fruit_weighing_by': 'truck',
            'step_fruit_gross_kg': sum(row.kilos for _, row, _, _, _ in plans),
        })
        return values

    def _stock_move(self, picking, product, quantity, lot, owner, source, dest, source_tag, target_tag, receipt):
        values = {
            'name': _('Conversión a granel %s') % (source_tag or target_tag).name,
            'origin': self.picking_id.name, 'company_id': self.company_id.id,
            'product_id': product.id, 'product_uom': product.uom_id.id, 'product_uom_qty': quantity,
            'location_id': source.id, 'location_dest_id': dest.id, 'picking_id': picking.id,
            'state': 'confirmed', 'picked': True, 'restrict_partner_id': owner.id,
            'step_packed_conversion_receipt_id': receipt.id if not picking else False,
            'move_line_ids': [Command.create({
                'company_id': self.company_id.id, 'product_id': product.id, 'product_uom_id': product.uom_id.id,
                'picking_id': picking.id, 'quantity': quantity, 'location_id': source.id, 'location_dest_id': dest.id,
                'lot_id': lot.id, 'owner_id': owner.id,
                'package_id': source_tag.id, 'result_package_id': target_tag.id, 'picked': True,
            })],
        }
        if picking:
            values['product_packaging_id'] = self.packaging_id.id
        return self.env['stock.move'].create(values)

    def _convert(self, plans):
        original = self.picking_id
        virtual = self.env['stock.location'].search([
            ('company_id', '=', self.company_id.id), ('usage', '=', 'production')], limit=1)
        if not virtual:
            raise UserError(_('Configure la ubicación virtual de Producción de la empresa.'))
        receipt = self.env['stock.picking'].create(self._receipt_values(plans, virtual))
        packages = self.env['stock.quant.package']
        no_picking = self.env['stock.picking']
        no_package = packages.browse()
        kg = self.env.ref('uom.product_uom_kgm')
        moves = self.env['stock.move']
        expected = {}
        for line, row, tag, detail, quant in plans:
            product = self.product_id
            amount = kg._compute_quantity(row.kilos, product.uom_id, round=False)
            owner, old_lot, location, received = quant.owner_id, quant.lot_id, quant.location_id, quant.in_date
            lot = self.env['stock.lot']
            if product.tracking == 'lot':
                name = old_lot.name or tag.name
                self.env.cr.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,0))',
                                    [f'steps-reception-lot:{self.company_id.id}:{product.id}:{name}'])
                lot = lot.search([('name', '=', name), ('product_id', '=', product.id),
                                  ('company_id', '=', self.company_id.id)])
                if len(lot) > 1:
                    raise UserError(_('El lote %s debe ser único en el producto y empresa.') % name)
                lot = lot or lot.create({'name': name, 'product_id': product.id, 'company_id': self.company_id.id})
            target = packages.create({
                'name': tag.name, 'is_fruit_tag': True, 'step_tag_kind': 'C',
                'step_process_reception_id': receipt.id, 'step_producer_id': detail.producer_id.id,
                'fundo_id': tag.fundo_id.id, 'especie_id': tag.especie_id.id, 'variedad_id': tag.variedad_id.id,
                'fruit_type': tag.fruit_type, 'fruit_category_id': tag.fruit_category_id.id,
                'step_export_season_id': tag.step_export_season_id.id, 'harvest_date': tag.harvest_date,
                'received_at': tag.received_at, 'step_packaging_id': self.packaging_id.id,
                'package_type_id': tag.package_type_id.id, 'box_count': int(line.boxes),
                'step_tag_line_ids': [Command.create({
                    'producer_id': detail.producer_id.id, 'product_id': product.id, 'quantity': amount,
                    'source_package_id': tag.id, 'kilos': row.kilos, 'boxes': line.boxes, 'lot_id': lot.id,
                })],
            })
            self.env['step.packing.picking.tag.line'].create({
                'picking_id': receipt.id, 'package_id': target.id, 'tag_number': tag.name,
                'product_id': product.id, 'packaging_id': self.packaging_id.id, 'stock_lot_id': lot.id,
                'quantity': line.boxes, 'box_count': line.boxes, 'kilos': row.kilos, 'gross_kg': row.kilos,
                'uom_id': product.uom_id.id, 'variety_id': tag.variedad_id.id,
            })
            remove = self._stock_move(no_picking, quant.product_id, quant.quantity, old_lot, owner,
                                      location, virtual, tag, no_package, receipt)
            remove._action_done(cancel_backorder=True)
            if remove.state != 'done' or any(q.quantity or q.reserved_quantity for q in tag.quant_ids):
                raise ValidationError(_('No se retiró íntegramente la fruta embalada.'))
            moves |= remove
            moves |= self._stock_move(receipt, product, amount, lot, owner, virtual, location, no_package, target, receipt)
            expected[target.id] = (owner, received)
            tag.step_tag_state = 'repalletized'
        receipt._check_step_fruit_reception()
        # The normal supplier-receipt validation assigns producer ownership.
        # These moves originate in Production and must keep the actual owner.
        receipt._action_done()
        if receipt.state != 'done' or any(move.state != 'done' for move in moves):
            raise ValidationError(_('No se pudo realizar el ingreso de fruta a proceso.'))
        receipt._step_set_conversion_receipt_dates(original.scheduled_date, original.date_done)
        if not self.company_id.currency_id.is_zero(sum(moves.stock_valuation_layer_ids.mapped('value'))):
            raise ValidationError(_('La conversión no conserva la valoración de inventario. Revise los costos de los productos.'))
        for row in receipt.fruit_tag_line_ids:
            target = row.package_id
            stock = target.quant_ids.filtered(lambda quant: quant.quantity or quant.reserved_quantity)
            detail = target.step_tag_line_ids
            owner, received = expected[target.id]
            if (len(stock) != 1 or stock.product_id != detail.product_id or stock.lot_id != detail.lot_id
                    or stock.owner_id != owner or stock.location_id != original.location_dest_id
                    or stock.reserved_quantity or float_compare(stock.quantity, detail.quantity,
                                                               precision_rounding=detail.product_id.uom_id.rounding)):
                raise ValidationError(_('El stock resultante no coincide con la tarja C.'))
            stock.in_date = received
            target.action_step_validate_tag()
        body = Markup('<p>%s</p><p>%s</p>') % (
            _('Conversión E a C: %(original)s → %(receipt)s.', original=original.name, receipt=receipt.name),
            _('Motivo: %s') % self.reason.strip())
        for picking in original | receipt:
            self.env['mail.message'].create({'model': picking._name, 'res_id': picking.id,
                'message_type': 'comment', 'subtype_id': self.env.ref('mail.mt_note').id,
                'author_id': self.env.user.partner_id.id, 'body': body, 'partner_ids': [Command.clear()]})
        return receipt

    def action_apply(self):
        self.ensure_one()
        self.check_access('write')
        self.picking_id._check_packed_correction()
        lines = self.line_ids.filtered('selected')
        if not lines:
            raise ValidationError(_('Seleccione las tarjas a convertir.'))
        with self.env.cr.savepoint():
            self._lock_sources(lines.receipt_line_id.package_id)
            self._check_product()
            plans = self._check_sources(lines)
            scoped = self.with_company(self.company_id).with_context(clean_context(self.env.context),
                                                                   _packed_conversion=_CONVERT)
            receipt = scoped._convert(plans)
        return {'type': 'ir.actions.act_window', 'res_model': 'stock.picking', 'res_id': receipt.id,
                'view_mode': 'form', 'target': 'current'}


class PackedToProcessLine(models.TransientModel):
    _name = 'step.packed.to.process.line'
    _description = 'Tarja E a convertir a proceso'

    wizard_id = fields.Many2one('step.packed.to.process', required=True, ondelete='cascade')
    receipt_line_id = fields.Many2one('step.packing.picking.tag.line', string='Tarja E', readonly=True, required=True)
    product_id = fields.Many2one(related='receipt_line_id.product_id')
    kilos = fields.Float(related='receipt_line_id.kilos')
    selected = fields.Boolean(string='Convertir')
    boxes = fields.Float(string='Envases a proceso', required=True, digits='Product Unit of Measure')


class PrepareAdvance(models.TransientModel):
    _inherit = 'step.producer.advance.prepare'

    def _receipt_sources(self):
        # The original E remains the only commercial receipt. The C receipt
        # and its downstream production are physical-only.
        return super()._receipt_sources().filtered(lambda receipt: not (receipt.step_packed_conversion_of_id or receipt.step_fruit_reversal_id))


class MonthlyFruitBill(models.TransientModel):
    _inherit = 'step.packing.monthly.fruit.bill'

    def _fruit_orders(self):
        orders = super()._fruit_orders()
        conversion_receipts = self.env['stock.picking'].search([
            ('company_id', '=', self.company_id.id), ('step_packed_conversion_of_id', '!=', False)])
        converted = conversion_receipts.fruit_tag_line_ids.package_id._advance_raw_descendants(self.company_id)
        for order in orders:
            inputs = order.step_packing_input_tag_ids
            if inputs & converted and inputs - converted:
                raise UserError(_('La OT %s mezcla fruta a proceso de compra original embalada con otra fruta. Revise la distribución de compra antes de generar su proforma.') % order.name)
        return orders.filtered(lambda order: not order.step_packing_input_tag_ids & converted)
