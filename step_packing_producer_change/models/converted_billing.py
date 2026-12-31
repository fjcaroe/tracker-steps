"""Use the physical raw receipt after an explicit packed-to-process conversion."""
from collections import defaultdict

from markupsafe import Markup
from odoo import Command, api, fields, models, _
from odoo.exceptions import AccessError, UserError, ValidationError

from odoo.addons.step_packing_fruit_proforma.purchase import _controlled
from odoo.addons.step_producer_advances.claims import RECEIPT_BASES, lock_companies, source_rows

from .packed_to_process import _MONTHLY_RECEIPTS


class Package(models.Model):
    _inherit = 'stock.quant.package'

    def _step_converted_raw_tags(self, company):
        exports = self.filtered(lambda tag: tag.step_tag_kind == 'E')
        raw = self.env['step.fruit.package.line'].search([
            ('source_package_id', 'in', exports.ids), ('package_id.step_tag_kind', '=', 'C'),
            ('package_id.step_process_reception_id.company_id', '=', company.id),
            ('package_id.step_process_reception_id.state', '=', 'done'),
            ('package_id.step_process_reception_id.step_packed_conversion_of_id', '!=', False),
        ]).package_id
        return raw.filtered(lambda tag: bool(tag.step_tag_line_ids.source_package_id
            & exports & tag.step_process_reception_id.step_packed_conversion_of_id.fruit_tag_line_ids.package_id))


class MonthlyFruitBill(models.TransientModel):
    _inherit = 'step.packing.monthly.fruit.bill'

    def _prepare_monthly_receipts(self, reuse_draft):
        scoped = self.with_context(_step_monthly_conversion=_MONTHLY_RECEIPTS)
        return super(MonthlyFruitBill, scoped)._prepare_monthly_receipts(reuse_draft)


class PurchaseOrder(models.Model):
    _inherit = 'purchase.order'

    step_has_converted_fruit = fields.Boolean(compute='_compute_step_has_converted_fruit')

    @api.depends('step_fruit_tag_ids', 'step_fruit_tag_ids.step_tag_state')
    def _compute_step_has_converted_fruit(self):
        for order in self:
            order.step_has_converted_fruit = bool(
                order.step_fruit_proforma and not order.step_advance_proforma
                and order.step_fruit_tag_ids._step_converted_raw_tags(order.company_id))

    def _step_conversion_origins(self, company, inputs):
        roots = self._monthly_receipt_tags(company, inputs)
        origin_tags = self.env['stock.quant.package'].sudo()
        for root in roots.filtered(lambda tag: tag.step_process_reception_id.step_packed_conversion_of_id):
            origin = root.step_process_reception_id.step_packed_conversion_of_id
            if origin.company_id == company:
                origin_tags |= root.step_tag_line_ids.source_package_id & origin.fruit_tag_line_ids.package_id
        return origin_tags

    def _step_check_converted_purchases(self, company, inputs):
        sources = self._step_conversion_origins(company, inputs)
        if not sources:
            return
        active = self.sudo().search([
            ('company_id', '=', company.id), ('step_fruit_proforma', '=', True),
            ('step_advance_proforma', '=', False), ('step_fruit_state', '!=', 'cancel'),
            ('step_fruit_tag_ids', 'in', sources.ids)])
        if active:
            raise UserError(_('La fruta a granel ya está incluida como embalada en %s. Actualice las fuentes de las proformas en borrador o revise los documentos aprobados antes de facturar.') % ', '.join(active.mapped('name')))

    def _monthly_check_receipt_claims(self, company, inputs):
        self._step_check_converted_purchases(company, inputs)
        return super()._monthly_check_receipt_claims(company, inputs)

    def _monthly_check_processed_claims(self, company, inputs):
        self._step_check_converted_purchases(company, inputs)
        return super()._monthly_check_processed_claims(company, inputs)

    def _monthly_check_advance_claims(self, company, tags, inputs, accepted=False):
        originals = self._step_conversion_origins(company, inputs)
        return super()._monthly_check_advance_claims(company, tags | originals.with_env(tags.env), inputs, accepted)

    def _fruit_check_tag_links(self):
        if (not self.step_advance_proforma and self.step_fruit_state == 'draft'
                and self.step_fruit_tag_ids._step_converted_raw_tags(self.company_id)):
            raise UserError(_('Actualice las fuentes de fruta convertida antes de aprobar la compra mensual.'))
        return super()._fruit_check_tag_links()

    def _step_converted_draft_rows(self, raw, old_rows):
        self.ensure_one()
        if self.step_monthly_basis != 'received':
            return []
        prices = self.step_monthly_pricelist_id
        if not prices or self.step_monthly_exchange_rate <= 0:
            raise UserError(_('La proforma debe conservar su lista mensual de precios y su tipo de cambio.'))
        self.env.cr.execute('SELECT id FROM product_pricelist WHERE id=%s FOR SHARE', [prices.id])
        self.env.cr.execute('SELECT id FROM product_pricelist_item WHERE pricelist_id=%s ORDER BY id FOR SHARE', [prices.id])
        day = self.date_order.date()
        reader = self.env['step.producer.advance.prepare'].with_company(self.company_id).create({
            'company_id': self.company_id.id, 'basis': 'received', 'date_from': self.step_fruit_period_start,
            'date_to': self.step_fruit_period_end, 'pricelist_id': prices.id, 'proforma_date': day,
            'net_due': day, 'vat_due': day})
        rows = [row for row in reader._received_rows(raw.step_process_reception_id) if row['tag_id'] in raw.ids]
        before = defaultdict(float)
        after = defaultdict(float)
        for row in old_rows:
            before[row['tag_id']] += row['quantity']
        for row in rows:
            tag = raw.browse(row['tag_id'])
            source = tag.step_tag_line_ids.source_package_id
            source.ensure_one()
            after[source.id] += row['quantity']
        if before.keys() != after.keys() or any(abs(before[key] - after[key]) > 0.005 for key in before):
            raise ValidationError(_('Los kilos de las tarjas a granel no coinciden con las fuentes embaladas.'))
        result = []
        for row in reader._price_rows(rows):
            if (row['producer_id'] != self.partner_id.id or row['species_id'] != self.step_fruit_species_id.id
                    or row['dte'] != self.step_fruit_dte_code
                    or row['retention_id'] != self.step_fruit_withholding_tax_id.id):
                raise ValidationError(_('La fruta convertida debe conservar productor, especie y régimen tributario.'))
            rate = self.step_monthly_exchange_rate
            row.update(species_name=prices.especie_id.display_name, pricelist_id=prices.id,
                       source_currency_id=prices.currency_id.id, exchange_rate=rate,
                       price_unit=row['source_price'] * rate, amount=row['source_amount'] * rate)
            result.append(row)
        reader.unlink()
        return result

    def _step_write_converted_draft(self, rows):
        self.ensure_one()
        by_variety = defaultdict(list)
        for row in rows:
            by_variety[row['variety_id']].append(row)
        commands = []
        for variety, sources in by_variety.items():
            dimensions = {(row['product_id'], row['uom_id'], row['expense_id'], tuple(row['tax_ids'])) for row in sources}
            if len(dimensions) != 1:
                raise ValidationError(_('La variedad %s contiene productos, unidades, cuentas o impuestos diferentes.') % sources[0]['variety_name'])
            product, unit, expense, taxes = next(iter(dimensions))
            qty = sum(row['quantity'] for row in sources)
            if qty <= 0:
                raise ValidationError(_('Las cantidades de la proforma deben ser positivas.'))
            tax = self.env['account.tax'].browse(taxes)
            mapped = self.fiscal_position_id.map_tax(tax) if self.fiscal_position_id else tax
            values = {
                'name': '%s / %s' % (sources[0]['species_name'], sources[0]['variety_name']),
                'product_id': product, 'product_qty': qty, 'product_uom': unit,
                'price_unit': sum(row['amount'] for row in sources) / qty,
                'discount': 0, 'taxes_id': [Command.set(mapped.ids)], 'step_fruit_variety_id': variety or False,
                'step_fruit_expense_account_id': expense, 'step_fruit_source_rows': sources,
                'step_fruit_contract_line_ids': [Command.set(sorted({row['contract_line_id'] for row in sources if row.get('contract_line_id')}))],
                'step_fruit_tag_line_ids': [Command.set(sorted({row['tag_line_id'] for row in sources}))],
            }
            line = self.order_line.filtered(lambda item: not item.display_type and item.step_fruit_variety_id.id == variety)
            if line:
                commands.append(Command.update(line.id, values))
            else:
                commands.append(Command.create(dict(values, date_planned=self.date_order)))
        for line in self.order_line.filtered(lambda item: not item.display_type and item.step_fruit_variety_id.id not in by_variety):
            commands.append(Command.delete(line.id))
        tags = self.env['stock.quant.package'].browse(sorted({row['tag_id'] for row in rows}))
        previous = self.step_fruit_tag_ids
        _controlled(previous - tags).write({'step_fruit_proforma_id': False})
        _controlled(tags - previous).write({'step_fruit_proforma_id': self.id})
        _controlled(self).write({
            'order_line': commands,
            'step_fruit_tag_ids': [Command.set(tags.ids)],
            'step_fruit_production_ids': [Command.set(sorted({row['production_id'] for row in rows if row.get('production_id')}))],
            'step_fruit_contract_ids': [Command.set(sorted({row['contract_id'] for row in rows if row.get('contract_id')}))],
            'step_fruit_receipt_ids': [Command.set(sorted({ident for row in rows for ident in row['receipt_ids']}))],
            'step_fruit_guide_refs': ', '.join(sorted({guide for row in rows for guide in row['receipt_guides']})),
        })
        self._fruit_check_sources()
        if not self.currency_id.is_zero(self.amount_untaxed - sum(row['amount'] for row in rows)):
            raise ValidationError(_('La proforma no conserva el importe de las fuentes resultantes.'))

    def action_step_update_converted_fruit(self):
        self.ensure_one()
        self.check_access('write')
        if not self.env.user.has_group('account.group_account_user') or self.company_id not in self.env.companies:
            raise AccessError(_('Se requiere acceso de Contabilidad en la empresa de la proforma.'))
        with self.env.cr.savepoint():
            self._fruit_lock()
            if (not self.step_fruit_proforma or self.step_advance_proforma or self.step_monthly_basis not in RECEIPT_BASES
                    or self.state != 'draft' or self.step_fruit_state != 'draft' or self.invoice_ids
                    or self.step_fruit_legacy_move_ids or self.picking_ids or self.order_line.move_ids
                    or self.order_line.invoice_lines or self.partner_ref or self.step_fruit_supplier_invoice_received):
                raise UserError(_('Actualice únicamente una proforma mensual por recepción en borrador y sin documentos vinculados.'))
            raw = self.step_fruit_tag_ids._step_converted_raw_tags(self.company_id)
            if not raw:
                return self._fruit_action()
            self.env.cr.execute('SELECT id FROM stock_quant_package WHERE id=ANY(%s) ORDER BY id FOR UPDATE', [raw.ids])
            raw.invalidate_recordset()
            originals = raw.step_tag_line_ids.source_package_id & self.step_fruit_tag_ids
            old_rows = source_rows(self)
            affected = [row for row in old_rows if row['tag_id'] in originals.ids]
            remaining = [row for row in old_rows if row['tag_id'] not in originals.ids]
            if ({row['tag_id'] for row in affected} != set(originals.ids)
                    or any(row.get('input_tag_id') or row.get('production_id') for row in affected)):
                raise UserError(_('Las fuentes embaladas no identifican las recepciones directas.'))
            other = raw.step_fruit_proforma_id.filtered(lambda order: order != self and order.step_fruit_state != 'cancel')
            if other:
                raise UserError(_('La fruta a granel pertenece a otra proforma activa. Revise los documentos antes de continuar.'))
            # Existing raw rows in this same draft are kept; replace just the
            # converted originals with raw rows that were missing.
            replacement = self._step_converted_draft_rows(raw, affected)
            present = {row['tag_line_id'] for row in remaining}
            rows = remaining + [row for row in replacement if row['tag_line_id'] not in present]
            if rows:
                self._step_write_converted_draft(rows)
            else:
                self.button_cancel()
            self.env['mail.message'].sudo().create({
                'model': self._name, 'res_id': self.id, 'message_type': 'comment',
                'subtype_id': self.env.ref('mail.mt_note').id, 'author_id': self.env.user.partner_id.id,
                'body': Markup('<p>%s</p>') % (_('Compra mensual actualizada: excluidas %s tarjas embaladas convertidas a granel.') % len(originals)),
                'partner_ids': [Command.clear()],
            })
        return self._fruit_action()
