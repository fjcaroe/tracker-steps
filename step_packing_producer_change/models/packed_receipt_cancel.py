from collections import defaultdict

from markupsafe import Markup
from odoo import Command, _, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tools.float_utils import float_compare
from odoo.tools.misc import clean_context

from odoo.addons.step_packing_reception_revision.models.receipt_reversal import _REVERSE
from odoo.addons.step_packing_fruit_proforma.purchase import _controlled
from odoo.addons.step_producer_advances.claims import lock_companies, source_rows


class Picking(models.Model):
    _inherit = 'stock.picking'

    def action_step_cancel_packed_receipt(self):
        self._check_packed_correction()
        return {'type': 'ir.actions.act_window', 'name': _('Anular recepción de fruta'),
                'res_model': 'step.packed.receipt.cancel', 'view_mode': 'form', 'target': 'new',
                'context': {'default_picking_id': self.id}}


class PackedReceiptCancel(models.TransientModel):
    _name = 'step.packed.receipt.cancel'
    _description = 'Anular recepción realizada de fruta embalada'
    _allow_sudo_commands = False

    picking_id = fields.Many2one('stock.picking', required=True, readonly=True)
    reason = fields.Char(string='Motivo', required=True)

    def _check_stock(self, receipt, tags):
        if (not tags or len(tags) != len(receipt.fruit_tag_line_ids)
                or receipt.return_ids or receipt.backorder_id or receipt.backorder_ids
                or receipt.step_packed_conversion_ids or receipt.location_id.usage != 'supplier'
                or receipt.location_dest_id.usage != 'internal'):
            raise UserError(_('La recepción debe provenir de un proveedor y conservar todas sus tarjas, sin devoluciones ni conversiones.'))
        tags.check_access('write')
        if (tags.step_packing_production_id or tags.step_export_shipment_ids or tags.step_guide_ids or tags.step_invoice_ids
                or self.env['step.packing.production'].sudo().search_count([
                    '|', ('step_packing_input_tag_ids', 'in', tags.ids), ('step_packing_output_tag_ids', 'in', tags.ids)], limit=1)
                or self.env['step.packing.repack.line'].sudo().search_count([
                    '|', ('source_package_id', 'in', tags.ids), ('target_package_id', 'in', tags.ids)], limit=1)
                or self.env['step.fruit.package.line'].sudo().search_count([('source_package_id', 'in', tags.ids)], limit=1)):
            raise UserError(_('Las tarjas tienen un proceso, repaletizado, despacho o factura vinculados.'))
        moves = receipt.move_ids
        lines = moves.move_line_ids.filtered(lambda line: line.quantity > 0)
        if (not lines or lines.result_package_id != tags or any(move.state != 'done' for move in moves)
                or moves.purchase_line_id or moves.move_dest_ids.filtered(lambda move: move.state != 'cancel')
                or moves.returned_move_ids.filtered(lambda move: move.state != 'cancel')
                or receipt.step_container_transfer_ids):
            raise UserError(_('El movimiento original tiene operaciones o documentos vinculados.'))
        history = self.env['stock.move.line'].sudo().search([
            ('state', '!=', 'cancel'), '|', ('package_id', 'in', tags.ids), ('result_package_id', 'in', tags.ids)])
        if history != lines:
            raise UserError(_('Las tarjas deben conservar sus movimientos de recepción originales.'))
        expected, actual = defaultdict(float), defaultdict(float)
        for line in lines:
            if (line.package_id or line.location_id != receipt.location_id
                    or line.location_dest_id != receipt.location_dest_id):
                raise UserError(_('La trazabilidad original de la recepción no es íntegra.'))
            key = (line.result_package_id, line.product_id, line.lot_id, line.owner_id)
            expected[key] += line.product_uom_id._compute_quantity(line.quantity, line.product_id.uom_id, round=False)
        for tag in tags:
            if tag.step_tag_kind != 'E' or tag.step_tag_state != 'validated' or tag.company_id != receipt.company_id:
                raise UserError(_('Las tarjas E deben estar validadas y pertenecer a la empresa receptora.'))
            for quant in tag.quant_ids.filtered(lambda q: q.quantity or q.reserved_quantity):
                if (quant.location_id != receipt.location_dest_id or quant.company_id != receipt.company_id
                        or quant.reserved_quantity or quant.quantity <= 0):
                    raise UserError(_('Las tarjas deben estar completas y sin reservas en la ubicación de recepción.'))
                actual[tag, quant.product_id, quant.lot_id, quant.owner_id] += quant.quantity
        if expected.keys() != actual.keys() or any(
                float_compare(actual[key], quantity, precision_rounding=key[1].uom_id.rounding)
                for key, quantity in expected.items()):
            raise UserError(_('Las existencias disponibles no coinciden con los movimientos originales.'))
        return lines

    def _drafts(self, receipt, tags):
        found = self.env['purchase.order'].sudo().search([
            ('company_id', '=', receipt.company_id.id), ('step_fruit_proforma', '=', True),
            ('step_fruit_state', '!=', 'cancel'), '|',
            ('step_fruit_tag_ids', 'in', tags.ids), ('step_fruit_receipt_ids', 'in', receipt.ids)])
        orders = self.env['purchase.order'].browse(found.ids)
        if not orders:
            return orders
        if not self.env.user.has_group('account.group_account_user'):
            raise AccessError(_('La recepción tiene proformas vinculadas. Se requiere acceso de Contabilidad para anularla.'))
        orders._fruit_lock()
        for order in orders:
            if (order.state != 'draft' or order.step_fruit_state != 'draft' or order.invoice_ids
                    or order.step_fruit_legacy_move_ids or order.picking_ids
                    or order.order_line.invoice_lines or order.order_line.move_ids
                    or order.step_fruit_supplier_invoice_received or order.partner_ref):
                raise UserError(_('La proforma %s tiene aprobación, factura o documentos vinculados. Revísela antes de anular.') % order.name)
            rows = source_rows(order)
            affected = [row for row in rows if row['tag_id'] in tags.ids]
            if (not affected or any(row.get('receipt_id') != receipt.id or row.get('production_id')
                                    or row.get('input_tag_id') for row in affected)
                    or any(receipt.id in row.get('receipt_ids', []) and row not in affected for row in rows)
                    or set(row['tag_id'] for row in affected) != set((order.step_fruit_tag_ids & tags).ids)):
                raise UserError(_('La proforma %s no identifica fuentes directas de esta recepción.') % order.name)
        return orders

    def _remove_draft_sources(self, orders, tags):
        for order in orders:
            remaining = [row for row in source_rows(order) if row['tag_id'] not in tags.ids]
            if not remaining:
                order.button_cancel()
                continue
            if order.step_advance_proforma:
                self.env['step.producer.advance.prepare']._write_draft_sources(order, remaining)
                continue
            commands = []
            for line in order.order_line.filtered(lambda item: not item.display_type):
                rows = line.step_fruit_source_rows or []
                keep = [row for row in rows if row['tag_id'] not in tags.ids]
                if keep == rows:
                    continue
                if not keep:
                    commands.append(Command.delete(line.id))
                    continue
                qty = sum(row['quantity'] for row in keep)
                if qty <= 0:
                    raise ValidationError(_('Las fuentes restantes deben tener cantidades positivas.'))
                commands.append(Command.update(line.id, {
                    'product_qty': qty, 'price_unit': sum(row['amount'] for row in keep) / qty,
                    'step_fruit_source_rows': keep,
                    'step_fruit_contract_line_ids': [Command.set(sorted({row['contract_line_id'] for row in keep if row.get('contract_line_id')}))],
                    'step_fruit_tag_line_ids': [Command.set(sorted({row['tag_line_id'] for row in keep}))],
                }))
            _controlled(tags.filtered(lambda tag: tag.step_fruit_proforma_id == order)).write({'step_fruit_proforma_id': False})
            _controlled(order).write({
                'order_line': commands,
                'step_fruit_tag_ids': [Command.set(sorted({row['tag_id'] for row in remaining}))],
                'step_fruit_production_ids': [Command.set(sorted({row['production_id'] for row in remaining if row.get('production_id')}))],
                'step_fruit_contract_ids': [Command.set(sorted({row['contract_id'] for row in remaining if row.get('contract_id')}))],
                'step_fruit_receipt_ids': [Command.set(sorted({ident for row in remaining for ident in row['receipt_ids']}))],
                'step_fruit_guide_refs': ', '.join(sorted({guide for row in remaining for guide in row['receipt_guides']})),
            })
            order._fruit_check_sources()
            if not order.currency_id.is_zero(order.amount_untaxed - sum(row['amount'] for row in remaining)):
                raise ValidationError(_('La proforma no conserva el valor de la fruta restante.'))

    def _return_stock(self, receipt, lines):
        scoped = self.with_context(clean_context(self.env.context), _step_fruit_reverse=_REVERSE, bypass_entire_pack=True)
        return_type = receipt.picking_type_id.return_picking_type_id or receipt.picking_type_id
        supplier = receipt.partner_id
        reversal = scoped.env['stock.picking'].create({
            'picking_type_id': return_type.id, 'company_id': receipt.company_id.id,
            'partner_id': supplier.id if not supplier.company_id or supplier.company_id == receipt.company_id else False,
            'location_id': receipt.location_dest_id.id, 'location_dest_id': receipt.location_id.id,
            'return_id': receipt.id, 'origin': _('Anulación de %s', receipt.name), 'step_fruit_reception_kind': False,
        })
        for original, details in lines.grouped('move_id').items():
            quantity = sum(line.product_uom_id._compute_quantity(line.quantity, original.product_uom, round=False)
                           for line in details)
            scoped.env['stock.move'].create({
                'name': original.name, 'picking_id': reversal.id, 'company_id': receipt.company_id.id,
                'product_id': original.product_id.id, 'product_uom': original.product_uom.id,
                'product_uom_qty': quantity, 'origin_returned_move_id': original.id,
                'location_id': reversal.location_id.id, 'location_dest_id': reversal.location_dest_id.id,
                'state': 'confirmed', 'picked': True,
                'move_line_ids': [Command.create({
                    'company_id': receipt.company_id.id, 'product_id': line.product_id.id,
                    'product_uom_id': line.product_uom_id.id, 'picking_id': reversal.id,
                    'quantity': line.quantity, 'lot_id': line.lot_id.id, 'owner_id': line.owner_id.id,
                    'package_id': line.result_package_id.id, 'result_package_id': False, 'picked': True,
                    'location_id': reversal.location_id.id, 'location_dest_id': reversal.location_dest_id.id,
                }) for line in details],
            })
        reversal.move_line_ids.write({'result_package_id': False})
        reversal._action_done()
        if (reversal.state != 'done'
                or any(q.quantity or q.reserved_quantity for q in lines.result_package_id.quant_ids)):
            raise ValidationError(_('La devolución debe retirar íntegramente las existencias de las tarjas.'))
        for original in lines.move_id:
            returned = reversal.move_ids.filtered(lambda move: move.origin_returned_move_id == original)
            values = original.stock_valuation_layer_ids | returned.stock_valuation_layer_ids
            if (not receipt.company_id.currency_id.is_zero(sum(values.mapped('value')))
                    or float_compare(sum(values.mapped('quantity')), 0, precision_rounding=original.product_id.uom_id.rounding)):
                raise ValidationError(_('La devolución no compensa la valoración original. Revise el costo del producto.'))
        return reversal

    def action_apply(self):
        self.ensure_one()
        self.check_access('write')
        receipt = self.picking_id.with_context(clean_context(self.env.context), _step_fruit_reverse=_REVERSE)
        receipt._check_packed_correction()
        if not (self.reason or '').strip():
            raise ValidationError(_('Indique el motivo de la anulación.'))
        with self.env.cr.savepoint():
            lock_companies(receipt.company_id)
            self.env.cr.execute('SELECT id FROM stock_picking WHERE id=%s FOR UPDATE', [receipt.id])
            tags = receipt.fruit_tag_line_ids.package_id
            self.env.cr.execute('SELECT id FROM stock_quant_package WHERE id=ANY(%s) ORDER BY id FOR UPDATE', [tags.ids])
            self.env.cr.execute('SELECT id FROM stock_quant WHERE package_id=ANY(%s) ORDER BY id FOR UPDATE', [tags.ids])
            self.env.invalidate_all()
            receipt._check_packed_correction()
            tags = receipt.fruit_tag_line_ids.package_id
            lines = self._check_stock(receipt, tags)
            drafts = self._drafts(receipt, tags)
            self._remove_draft_sources(drafts, tags)
            reversal = self.with_context(_step_fruit_reverse=_REVERSE)._return_stock(receipt, lines)
            tags.write({'step_tag_state': 'void'})
            receipt.write({'step_fruit_reversal_id': reversal.id, 'step_fruit_reversal_reason': self.reason.strip()})
            self.env['mail.message'].sudo().create({
                'model': receipt._name, 'res_id': receipt.id, 'message_type': 'comment',
                'subtype_id': self.env.ref('mail.mt_note').id, 'author_id': self.env.user.partner_id.id,
                'body': Markup('<p>%s</p>') % (_('Recepción anulada mediante %s. Motivo: %s') % (reversal.name, self.reason.strip())),
                'partner_ids': [Command.clear()],
            })
        return {'type': 'ir.actions.act_window', 'res_model': receipt._name, 'res_id': receipt.id,
                'view_mode': 'form', 'target': 'current'}
