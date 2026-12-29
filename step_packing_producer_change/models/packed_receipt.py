from collections import defaultdict
from hashlib import sha256

from markupsafe import Markup
from odoo import Command, _, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tools.float_utils import float_compare
from odoo.tools.misc import clean_context

from odoo.addons.step_inventory_packing.models.fruit_package import StepFruitPackageLine, StockQuantPackage
from odoo.addons.step_packing_reception_revision.models.product_correction import _CORRECTION


class Picking(models.Model):
    _inherit = 'stock.picking'

    def _check_packed_correction(self):
        self.ensure_one()
        self.check_access('write')
        levels = getattr(self.env.user, '_step_application_levels', lambda: None)()
        if (not self.env.user.has_group('stock.group_stock_manager') or self.company_id not in self.env.companies
                or levels is not None and levels.get('packing', 0) < 2 and not self.env.su):
            raise AccessError(_('Se requiere permiso de modificación de Packing e Inventario en la empresa activa.'))
        if (self.state != 'done' or self.picking_type_code != 'incoming'
                or self.step_fruit_reception_kind != 'packed' or self.step_fruit_reversal_id):
            raise UserError(_('Seleccione una recepción vigente de fruta embalada realizada.'))

    def action_step_correct_packed_receipt(self):
        self._check_packed_correction()
        lines = [Command.create({'receipt_line_id': row.id, 'fundo_id': (row.package_id.fundo_id or self.fruit_fundo_id).id,
                  'product_id': row.product_id.id, 'packaging_id': row.packaging_id.id}) for row in self.fruit_tag_line_ids]
        wizard = self.env['step.packed.receipt.correction'].create({
            'picking_id': self.id, 'producer_id': self.partner_id.id, 'fundo_id': self.fruit_fundo_id.id,
            'guide_number': self.fruit_guide_number, 'receipt_signature': self._packed_correction_signature(),
            'scheduled_date': self.scheduled_date, 'date_done': self.date_done,
            'line_ids': lines,
        })
        return {'type': 'ir.actions.act_window', 'name': _('Corregir recepción embalada'),
                'res_model': wizard._name, 'res_id': wizard.id, 'view_mode': 'form', 'target': 'new'}

    def _packed_correction_signature(self):
        self.ensure_one()
        values = (self.partner_id.id, self.fruit_fundo_id.id, self.fruit_guide_number,
                  self.scheduled_date, self.date_done,
                  [(row.id, row.package_id.id, row.package_id.fundo_id.id, row.product_id.id, row.packaging_id.id,
                    row.quantity, row.kilos, row.box_count) for row in self.fruit_tag_line_ids.sorted('id')])
        return sha256(repr(values).encode()).hexdigest()


class PackedReceiptCorrection(models.TransientModel):
    _name = 'step.packed.receipt.correction'
    _description = 'Corregir recepción de fruta embalada'

    picking_id = fields.Many2one('stock.picking', required=True, readonly=True)
    receipt_signature = fields.Char(required=True, readonly=True)
    company_id = fields.Many2one(related='picking_id.company_id')
    producer_id = fields.Many2one('res.partner', string='Recibido de', required=True,
                                 domain="[('active', '=', True), ('is_productor', '=', True)]")
    fundo_id = fields.Many2one('step.fundo', string='Fundo de la recepción', required=True)
    guide_number = fields.Char('Número de guía')
    scheduled_date = fields.Datetime('Fecha prevista')
    date_done = fields.Datetime('Fecha efectiva')
    line_ids = fields.One2many('step.packed.receipt.correction.line', 'wizard_id', string='Tarjas')
    reason = fields.Char('Motivo')

    def _check_farm(self, farm):
        farm.check_access('read')
        if farm.partner_id != self.producer_id or 'active' in farm._fields and not farm.active:
            raise ValidationError(_('Seleccione fundos activos del productor indicado.'))
        if farm.company_id and farm.company_id != self.company_id and self.company_id not in farm.company_ids:
            raise ValidationError(_('El fundo no está habilitado para la empresa receptora.'))

    def _lock_receipt(self, tags):
        if 'step.producer.advance.prepare' in self.env:
            from odoo.addons.step_producer_advances.claims import lock_companies
            lock_companies(self.company_id)
        self.env.cr.execute('SELECT id FROM stock_picking WHERE id=%s FOR UPDATE', [self.picking_id.id])
        self.env.cr.execute('SELECT id FROM stock_quant_package WHERE id=ANY(%s) ORDER BY id FOR UPDATE', [tags.ids])
        self.env.cr.execute('SELECT id FROM stock_quant WHERE package_id=ANY(%s) ORDER BY id FOR UPDATE', [tags.ids])
        self.env.invalidate_all()
        self.picking_id._check_packed_correction()
        if (self.picking_id._packed_correction_signature() != self.receipt_signature or self.picking_id.return_ids
                or self.picking_id.backorder_ids or self.picking_id.backorder_id
                or self.line_ids.receipt_line_id != self.picking_id.fruit_tag_line_ids
                or len(self.line_ids) != len(tags) or self.line_ids.receipt_line_id.package_id != tags):
            raise UserError(_('La recepción cambió o tiene devoluciones. Revise la trazabilidad y vuelva a abrirla.'))

    def _affected_drafts(self, tags):
        orders = self.env['purchase.order']
        if 'step_fruit_proforma' not in orders._fields:
            return orders
        matched = orders.sudo().search([('company_id', '=', self.company_id.id),
            ('step_fruit_proforma', '=', True), ('step_fruit_state', '!=', 'cancel'),
            ('step_fruit_tag_ids', 'in', tags.ids)])
        orders = orders.browse(matched.ids)
        if orders:
            orders._fruit_lock()
            if 'step.producer.advance.prepare' not in self.env or any(
                    not order.step_advance_proforma or order.step_advance_basis not in ('packed_received', 'processed')
                    or order.state != 'draft' or order.step_fruit_state != 'draft'
                    or order.invoice_ids or order.step_fruit_legacy_move_ids or order.picking_ids
                    or order.order_line.invoice_lines or order.order_line.move_ids for order in orders):
                raise UserError(_('Una tarja está vinculada a una proforma que no puede regenerarse como anticipo en borrador.'))
        return orders

    def _regenerate(self, orders, rows, dates_changed=False):
        if not orders:
            return orders
        from odoo.addons.step_producer_advances.claims import source_rows

        replacements = self.env['purchase.order']
        receipt = self.picking_id
        for order in orders:
            prepare = self.env['step.producer.advance.prepare'].with_company(order.company_id).create({
                'company_id': order.company_id.id, 'basis': order.step_advance_basis,
                'date_from': order.step_fruit_period_start, 'date_to': order.step_fruit_period_end,
                'process_cutoff': order.step_advance_cutoff, 'proforma_date': order.date_order.date(),
                'net_due': order.step_advance_net_due, 'vat_due': order.step_advance_vat_due,
                'pricelist_id': order.step_advance_pricelist_id.id,
                'excluded_product_ids': [Command.set(order.step_advance_excluded_product_ids.ids)],
            })
            prepare._validate_selection()
            if dates_changed and not prepare.date_from <= prepare._receipt_day(receipt) <= prepare.date_to:
                raise UserError(_('La fecha corregida queda fuera del período del anticipo en borrador. '
                                  'Cancele ese anticipo y vuelva a prepararlo para el período correcto.'))
            prices = prepare.pricelist_id
            self.env.cr.execute('SELECT id FROM product_pricelist WHERE id=%s FOR SHARE', [prices.id])
            self.env.cr.execute('SELECT id FROM product_pricelist_item WHERE pricelist_id=%s ORDER BY id FOR SHARE', [prices.id])
            affected = order.step_fruit_tag_ids & rows.package_id
            relevant = [row for row in source_rows(order) if row['tag_id'] in affected.ids]
            remaining = [row for row in source_rows(order) if row['tag_id'] not in affected.ids]
            if ({row['tag_id'] for row in relevant} != set(affected.ids) or any(
                    row['receipt_id'] != receipt.id or row.get('input_tag_id') or row.get('production_id')
                    for row in relevant)):
                raise UserError(_('El anticipo no identifica las fuentes directas de esta recepción.'))
            fresh = [dict(prepare._row(tag, tag.step_tag_line_ids, receipt), quantity=tag.step_tag_line_ids.kilos,
                          received_kg=tag.step_tag_line_ids.kilos, export_ratio=row['export_ratio'])
                     for row in relevant for tag in affected.filtered(lambda tag: tag.id == row['tag_id'])]
            if any(row['priced_product_id'] in prepare.excluded_product_ids.ids for row in fresh):
                raise UserError(_('El producto corregido está excluido de la proforma original.'))
            groups = defaultdict(list)
            for row in prepare._price_rows(fresh):
                groups[(row['producer_id'], row['species_id'], row['dte'], row['retention_id'])].append(row)
            previous = (order.partner_id.id, order.step_fruit_species_id.id,
                        order.step_fruit_dte_code, order.step_fruit_withholding_tax_id.id)
            retained = remaining + groups.pop(previous, [])
            if retained:
                prepare._write_draft_sources(order, retained)
                replacements |= order
            else:
                order.button_cancel()
            for key, values in groups.items():
                replacements |= prepare._prepare_group(key, values)
        return replacements

    def _plan(self, edit, history):
        row, product, packaging = edit.receipt_line_id, edit.product_id, edit.packaging_id
        tag = row.package_id
        detail = tag.step_tag_line_ids
        quant = tag.quant_ids.filtered(lambda item: item.quantity or item.reserved_quantity)
        old = row.product_id
        originals = history.filtered(lambda line: line.picking_id == self.picking_id
                                     and line.result_package_id == tag and line.state == 'done')
        producer = self.picking_id.fruit_fundo_id.partner_id or self.picking_id.partner_id
        if (tag.step_tag_kind != 'E' or tag.step_tag_state != 'validated' or tag.company_id != self.company_id
                or len(detail) != 1 or len(quant) != 1 or not originals or any(
                    move.move_id.step_receipt_correction_line_id != row for move in history - originals)
                or quant.location_id != self.picking_id.location_dest_id or quant.location_id.usage != 'internal'
                or quant.quantity <= 0 or quant.reserved_quantity or quant.company_id != self.company_id
                or quant.product_id != old or detail.product_id != old
                or detail.producer_id != producer or tag.step_producer_id != producer
                or quant.owner_id and quant.owner_id not in (producer | self.company_id.partner_id)
                or float_compare(quant.quantity, detail.quantity, precision_rounding=old.uom_id.rounding)):
            raise UserError(_('La tarja %s debe conservar sus existencias completas y sin uso ni reservas.') % tag.name)
        edit.check_access('read')
        product.check_access('read')
        packaging.check_access('read')
        self._check_farm(edit.fundo_id)
        if (not product.active or not product.is_storable or product.tracking != old.tracking
                or product.tracking == 'serial' or product.tracking == 'lot' and not quant.lot_id
                or packaging.product_id != product or packaging.qty <= 0 or packaging.step_packaging_group != 'export'
                or any(company not in self.company_id.parent_ids for company in product.company_id | packaging.company_id)):
            raise ValidationError(_('Seleccione un producto almacenable y su embalaje de exportación autorizado.'))
        kg = self.env.ref('uom.product_uom_kgm')
        amount = quant.quantity
        if product != old or packaging != row.packaging_id:
            amount = (kg._compute_quantity(row.kilos, product.uom_id, round=False)
                      if product.uom_id.category_id == kg.category_id else row.box_count * packaging.qty)
        if amount <= 0:
            raise ValidationError(_('La cantidad corregida debe ser positiva.'))
        owner = self.producer_id if quant.owner_id == producer and producer != self.company_id.partner_id else quant.owner_id
        return detail, quant, owner, amount

    def _replace_stock(self, row, quant, owner, product, amount):
        old, old_owner, old_lot, location, received = (
            quant.product_id, quant.owner_id, quant.lot_id, quant.location_id, quant.in_date)
        if (old == product and owner == old_owner and not float_compare(amount, quant.quantity,
                                                                       precision_rounding=old.uom_id.rounding)):
            return old_lot
        lot = self.env['step.reception.product.correction'].new({
            'picking_id': self.picking_id.id, 'product_id': product.id,
        })._replacement_lot(old_lot) if old != product else old_lot
        tag = row.package_id
        moves = self.env['stock.move'].with_company(self.company_id).with_context(
            clean_context(self.env.context), _receipt_product_correction=_CORRECTION, inventory_mode=False)
        foreign = all(partner and partner != self.company_id.partner_id for partner in (old_owner, owner))
        for direction, item, partner, stock_lot, quantity in (
                ('remove', old, old_owner, old_lot, quant.quantity), ('add', product, owner, lot, amount)):
            adjustment = item.with_company(self.company_id).property_stock_inventory
            if (not adjustment or adjustment.scrap_location or adjustment.usage != 'inventory'
                    or adjustment.company_id and adjustment.company_id != self.company_id):
                raise UserError(_('Configure la ubicación nativa de ajuste de inventario de la empresa.'))
            remove = direction == 'remove'
            origin, destination = (location, adjustment) if remove else (adjustment, location)
            move = moves.create({
                'name': _('Corrección de recepción embalada %s') % tag.name, 'origin': self.picking_id.name,
                'company_id': self.company_id.id, 'product_id': item.id, 'product_uom': item.uom_id.id,
                'product_uom_qty': quantity, 'location_id': origin.id, 'location_dest_id': destination.id,
                'state': 'confirmed', 'is_inventory': True, 'picked': True, 'restrict_partner_id': partner.id,
                'picking_id': False, 'step_receipt_correction_line_id': row.id,
                'step_receipt_correction_direction': direction, 'step_receipt_correction_reason': self.reason.strip(),
                'move_line_ids': [Command.create({
                    'product_id': item.id, 'product_uom_id': item.uom_id.id, 'quantity': quantity,
                    'location_id': origin.id, 'location_dest_id': destination.id, 'owner_id': partner.id,
                    'lot_id': stock_lot.id, 'package_id': tag.id if remove else False,
                    'result_package_id': tag.id if not remove else False, 'picked': True,
                })],
            })
            move._action_done(cancel_backorder=True)
            if move.state != 'done' or move.picking_id or foreign and move.stock_valuation_layer_ids:
                raise ValidationError(_('No se pudo conservar la trazabilidad de inventario de la corrección.'))
        new_stock = tag.quant_ids.filtered(lambda item: item.quantity or item.reserved_quantity)
        if (len(new_stock) != 1 or new_stock.owner_id != owner or new_stock.product_id != product
                or new_stock.lot_id != lot or new_stock.location_id != location or new_stock.reserved_quantity
                or float_compare(new_stock.quantity, amount, precision_rounding=product.uom_id.rounding)):
            raise ValidationError(_('El stock resultante no coincide con la tarja corregida.'))
        new_stock.in_date = received
        return lot

    def _write_receipt_dates(self):
        receipt = self.picking_id
        receipt._check_packed_correction()
        receipt.flush_recordset(['scheduled_date', 'date_done', 'write_uid', 'write_date'])
        # The native scheduled-date inverse refuses completed transfers and
        # propagates dates to moves. This correction is limited to the header.
        self.env.cr.execute(
            'UPDATE stock_picking SET scheduled_date=%s, date_done=%s, write_uid=%s, write_date=%s WHERE id=%s',
            [self.scheduled_date or None, self.date_done or None, self.env.uid, fields.Datetime.now(), receipt.id])
        receipt.invalidate_recordset(['scheduled_date', 'date_done', 'write_uid', 'write_date'], flush=False)
        receipt.modified(['scheduled_date', 'date_done'])

    def action_apply(self):
        self.ensure_one()
        self.check_access('write')
        receipt = self.picking_id
        receipt._check_packed_correction()
        tags = self.line_ids.receipt_line_id.package_id
        self.producer_id.check_access('read')
        if not tags or not self.producer_id.active or not self.producer_id.is_productor or not (self.reason or '').strip():
            raise ValidationError(_('Seleccione un productor activo y registre el motivo.'))
        with self.env.cr.savepoint():
            self._lock_receipt(tags)
            self._check_farm(self.fundo_id)
            for records in (tags, tags.step_tag_line_ids, self.line_ids.receipt_line_id):
                records.check_access('write')
            if (tags.step_packing_production_id or tags.step_export_shipment_ids or tags.step_guide_ids or tags.step_invoice_ids
                    or self.env['step.packing.production'].sudo().search_count([
                        '|', ('step_packing_input_tag_ids', 'in', tags.ids), ('step_packing_output_tag_ids', 'in', tags.ids)], limit=1)
                    or self.env['step.packing.repack.line'].sudo().search_count([
                        '|', ('source_package_id', 'in', tags.ids), ('target_package_id', 'in', tags.ids)], limit=1)
                    or self.env['step.fruit.package.line'].sudo().search_count([('source_package_id', 'in', tags.ids)], limit=1)):
                raise UserError(_('No se corrigen tarjas usadas en otro proceso, repaletizado o documento de despacho.'))
            history = self.env['stock.move.line'].sudo().search([('state', '!=', 'cancel'), '|',
                ('package_id', 'in', tags.ids), ('result_package_id', 'in', tags.ids)])
            guide = (self.guide_number or '').strip()
            header_changed = (receipt.partner_id != self.producer_id or receipt.fruit_fundo_id != self.fundo_id
                              or (receipt.fruit_guide_number or '') != guide)
            edits = self.line_ids.filtered(lambda line: header_changed or line.fundo_id != line.receipt_line_id.package_id.fundo_id
                or line.product_id != line.receipt_line_id.product_id or line.packaging_id != line.receipt_line_id.packaging_id)
            previous_dates = (receipt.scheduled_date, receipt.date_done)
            new_dates = (self.scheduled_date, self.date_done)
            dates_changed = previous_dates != new_dates
            if dates_changed and any(old and not new for old, new in zip(previous_dates, new_dates)):
                raise ValidationError(_('Las fechas existentes de una recepción realizada no se pueden eliminar.'))
            if not edits and not dates_changed:
                raise UserError(_('Indique al menos un cambio en la recepción o sus tarjas.'))
            affected = self.line_ids if dates_changed else edits
            plans = [(edit, self._plan(edit, history.filtered(lambda line: edit.receipt_line_id.package_id in
                      (line.package_id | line.result_package_id)))) for edit in edits]
            drafts = self._affected_drafts(affected.receipt_line_id.package_id)
            previous = (receipt.partner_id.display_name, receipt.fruit_fundo_id.display_name, receipt.fruit_guide_number or '')
            if header_changed:
                receipt.write({'partner_id': self.producer_id.id, 'fruit_fundo_id': self.fundo_id.id, 'fruit_guide_number': guide})
            if dates_changed:
                self._write_receipt_dates()
            for edit, (detail, quant, owner, amount) in plans:
                row, product = edit.receipt_line_id, edit.product_id
                lot = self._replace_stock(row, quant, owner, product, amount)
                detail._check_open_ot()
                super(StepFruitPackageLine, detail).write({'producer_id': self.producer_id.id,
                    'product_id': product.id, 'lot_id': lot.id, 'quantity': amount})
                super(StockQuantPackage, row.package_id).write({'step_producer_id': self.producer_id.id,
                    'fundo_id': edit.fundo_id.id, 'step_packaging_id': edit.packaging_id.id})
                row.with_context(_receipt_product_correction=_CORRECTION).write({'product_id': product.id,
                    'packaging_id': edit.packaging_id.id, 'stock_lot_id': lot.id, 'quantity': amount,
                    'uom_id': product.uom_id.id})
                row.package_id._check_step_tag()
            regenerated = self._regenerate(drafts, affected.receipt_line_id, dates_changed=dates_changed)
            body = Markup('<p>%s</p><p>%s</p><p>%s</p>') % (
                _('Corrección de fruta embalada: %s') % self.reason.strip(),
                _('Origen anterior: %(producer)s / %(farm)s / %(guide)s', producer=previous[0], farm=previous[1], guide=previous[2]),
                _('Tarjas: %(tags)s. Anticipos en borrador: %(drafts)s',
                  tags=', '.join(affected.receipt_line_id.mapped('tag_number')), drafts=', '.join(regenerated.mapped('name'))),
            )
            if dates_changed:
                body += Markup('<p>%s</p><p>%s</p>') % (
                    _('Fecha prevista (UTC): %(old)s → %(new)s',
                      old=previous_dates[0] or '-', new=new_dates[0] or '-'),
                    _('Fecha efectiva (UTC): %(old)s → %(new)s',
                      old=previous_dates[1] or '-', new=new_dates[1] or '-'),
                )
            self.env['mail.message'].create({'model': receipt._name, 'res_id': receipt.id,
                'message_type': 'comment', 'subtype_id': self.env.ref('mail.mt_note').id,
                'author_id': self.env.user.partner_id.id, 'body': body, 'partner_ids': [Command.clear()]})
        return {'type': 'ir.actions.act_window_close'}


class PackedReceiptCorrectionLine(models.TransientModel):
    _name = 'step.packed.receipt.correction.line'
    _description = 'Corrección de tarja de fruta embalada'

    wizard_id = fields.Many2one('step.packed.receipt.correction', required=True, ondelete='cascade')
    receipt_line_id = fields.Many2one('step.packing.picking.tag.line', string='Tarja E', required=True, readonly=True)
    producer_id = fields.Many2one(related='wizard_id.producer_id')
    fundo_id = fields.Many2one('step.fundo', string='Fundo', required=True)
    product_id = fields.Many2one('product.product', string='Producto', required=True)
    # Historical receipts can lack a packaging master. The material correction
    # still validates the chosen packaging in _plan; date-only edits need none.
    packaging_id = fields.Many2one('product.packaging', string='Embalaje')
