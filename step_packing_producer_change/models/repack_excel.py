"""Native stock distribution and value-preserving relabeling on imported repalletizations."""
from collections import defaultdict
from markupsafe import escape

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.addons.step_inventory_packing.models.fruit_package import StockQuantPackage, StepFruitPackageLine
from odoo.tools.float_utils import float_compare, float_round

IMPORT = object()


class Repack(models.Model):
    _inherit = 'step.packing.repack'

    excel_folio = fields.Char('Folio Excel', copy=False, readonly=True, index=True)
    excel_digest = fields.Char(copy=False, readonly=True)
    excel_conversion_picking_ids = fields.Many2many(
        'stock.picking', 'step_repack_excel_conversion_rel', 'repack_id', 'picking_id',
        string='Movimientos de reclasificación', readonly=True, copy=False)

    _sql_constraints = [
        ('excel_folio_company_unique', 'unique(company_id,excel_folio)',
         'Ya existe un repaletizado con este folio Excel en la compañía.'),
    ]

    @api.model_create_multi
    def create(self, vals_list):
        if self.env.context.get('_repack_excel') is not IMPORT and any(
                {'excel_folio', 'excel_digest', 'excel_conversion_picking_ids'} & vals.keys() for vals in vals_list):
            raise UserError(_('Use la importación de repaletizados por Excel.'))
        return super().create(vals_list)

    def write(self, vals):
        if self.env.context.get('_repack_excel') is not IMPORT:
            if {'excel_folio', 'excel_digest', 'excel_conversion_picking_ids'} & vals.keys():
                raise UserError(_('Use la importación de repaletizados por Excel.'))
            if any(self.mapped('excel_folio')) and {'line_ids', 'selected_source_ids', 'company_id',
                    'consume_pallet_materials', 'state', 'picking_id', 'date', 'process_type_id', 'packing_partner_id', 'packing_line_id'} & vals.keys():
                raise UserError(_('La distribución importada conserva los datos revisados del Excel.'))
        return super().write(vals)

    def _excel_stock(self):
        self.ensure_one()
        if self.state != 'draft' or not self.line_ids or self.company_id != self.env.company:
            raise UserError(_('Abra el repaletizado creado en su empresa activa.'))
        lines = self.line_ids
        sources, targets = lines.source_package_id, lines.target_package_id
        packages = sources | targets
        self.env.cr.execute('SELECT id FROM stock_quant_package WHERE id=ANY(%s) ORDER BY id FOR UPDATE', [packages.ids])
        self.env.cr.execute('SELECT id FROM stock_quant WHERE package_id=ANY(%s) ORDER BY id FOR UPDATE', [packages.ids])
        packages.invalidate_recordset()
        packages.quant_ids.invalidate_recordset()
        packages.step_tag_line_ids.invalidate_recordset()
        if sources & targets or any(not p.is_fruit_tag for p in packages):
            raise ValidationError(_('Las tarjas de entrada y salida deben ser distintas y de fruta.'))
        if any(p.company_id != self.company_id or p.step_tag_state != 'validated' or p.step_reserved_ids
               or p.step_export_shipment_ids or p.step_guide_ids for p in sources):
            raise ValidationError(_('Las tarjas de origen deben estar vigentes, sin reserva o despacho, en la empresa activa.'))
        if any(p.step_tag_state != 'created' or p.step_tag_line_ids or any(q.quantity or q.reserved_quantity
                   for q in p.quant_ids) for p in targets):
            raise ValidationError(_('Las tarjas de destino deben estar creadas y vacías.'))
        if self.env['stock.move.line'].sudo().search_count([
                ('state', '!=', 'cancel'), '|', ('package_id', 'in', targets.ids),
                ('result_package_id', 'in', targets.ids)], limit=1):
            raise ValidationError(_('Las tarjas de destino no deben tener movimientos anteriores.'))
        if any(p.company_id and p.company_id != self.company_id for p in targets):
            raise ValidationError(_('Las tarjas de destino deben pertenecer a la empresa activa.'))
        if self.process_type_id.step_category != 'correction' or self.consume_pallet_materials:
            raise ValidationError(_('Elija un tipo de corrección de repaletizado.'))
        if self.process_type_id.company_id and self.process_type_id.company_id != self.company_id:
            raise ValidationError(_('El tipo de proceso debe pertenecer a la empresa activa.'))
        if self.packing_line_id.company_id and self.packing_line_id.company_id != self.company_id:
            raise ValidationError(_('La línea debe pertenecer a la empresa activa.'))
        if set(lines.excel_source_detail_id.ids) != set(sources.step_tag_line_ids.ids):
            raise ValidationError(_('Distribuya proporcionalmente cada detalle de tarja de origen.'))
        quants = sources.quant_ids.filtered(lambda q: q.quantity or q.reserved_quantity)
        locations = quants.location_id
        if len(locations) != 1 or locations.usage != 'internal' or any(q.reserved_quantity or q.quantity <= 0
                or q.company_id != self.company_id for q in quants):
            raise ValidationError(_('El stock de las tarjas debe estar íntegro y libre en una sola ubicación interna.'))
        box_digits = self.env['decimal.precision'].precision_get('Product Unit of Measure')
        kg_digits = self.env['decimal.precision'].precision_get('Stock Weight')
        quant_totals = defaultdict(float)
        detail_quants = {}
        for detail in sources.step_tag_line_ids:
            matching = quants.filtered(lambda q: q.package_id == detail.package_id
                and q.product_id == detail.product_id and q.lot_id == detail.lot_id)
            if len(matching) != 1:
                raise ValidationError(_('La tarja %s no conserva un stock único por producto y lote.') % detail.package_id.name)
            detail_quants[detail.id] = matching
            quant_totals[matching] += detail.quantity
        if set(quant_totals) != set(quants) or any(float_compare(q.quantity, amount,
                precision_rounding=q.product_id.uom_id.rounding) for q, amount in quant_totals.items()):
            raise ValidationError(_('Las existencias no coinciden con el saldo de los detalles.'))
        remaining = {}
        for detail in sources.step_tag_line_ids:
            assigned = lines.filtered(lambda line: line.excel_source_detail_id == detail)
            amounts = tuple(sum(assigned.mapped(key)) for key in ('quantity', 'boxes', 'kilos'))
            if min(amounts) <= 0 or min(detail.quantity, detail.boxes, detail.kilos) <= 0:
                raise ValidationError(_('La distribución y el saldo deben tener cantidades positivas.'))
            precisions = (box_digits, box_digits, kg_digits)
            available = (detail.quantity, detail.boxes, detail.kilos)
            if any(float_compare(amount, balance, precision_digits=digits) > 0
                   for amount, balance, digits in zip(amounts, available, precisions)):
                raise ValidationError(_('La salida supera el saldo disponible de la tarja %s.') % detail.package_id.name)
            rest = tuple(float_round(balance - amount, precision_digits=digits)
                         for amount, balance, digits in zip(amounts, available, precisions))
            if any(rest) and min(rest) <= 0:
                raise ValidationError(_('La salida debe mantener cajas, kilos y cantidad proporcionales.'))
            fraction = amounts[1] / detail.boxes
            # Multiple contributions can accumulate a rounding unit per row.
            if any(abs(amount - balance * fraction) > len(assigned) * 10 ** -digits + 1e-8
                   for amount, balance, digits in zip(amounts, available, precisions)):
                raise ValidationError(_('La salida no es proporcional al saldo vigente de la tarja %s.') % detail.package_id.name)
            remaining[detail.id] = rest
        allocations = []
        for line in lines:
            detail = line.excel_source_detail_id
            target = line.target_package_id
            product = line.excel_target_product_id
            if (detail.package_id != line.source_package_id or detail.product_id != line.product_id
                    or detail.producer_id != line.producer_id):
                raise ValidationError(_('El detalle de origen cambió desde la revisión del Excel.'))
            matching = detail_quants[detail.id]
            if not product.is_storable or product.tracking == 'serial':
                raise ValidationError(_('Seleccione un producto almacenable sin seguimiento por serie.'))
            if target.step_tag_kind not in (detail.package_id.step_tag_kind, 'E') or (
                    target.step_tag_kind != detail.package_id.step_tag_kind and detail.package_id.step_tag_kind != 'C'):
                raise ValidationError(_('Solo se permite conservar el tipo o pasar de C a E.'))
            for field in ('especie_id', 'variedad_id', 'fruit_type'):
                if target[field] != detail.package_id[field]:
                    raise ValidationError(_('La especie, variedad y tipo de fruta deben conservarse.'))
            if target.step_packaging_id and target.step_packaging_id.product_id != product:
                raise ValidationError(_('El embalaje debe corresponder al producto de destino.'))
            if target.commercial_producer_id != detail.package_id.commercial_producer_id and not self.process_type_id.changes_commercial_producer:
                raise ValidationError(_('Para cambiar el productor comercial use Cambio Productor.'))
            target._check_commercial_producer()
            if line.excel_target_boxes <= 0 or line.excel_target_quantity <= 0:
                raise ValidationError(_('Las cajas y cantidad de destino deben ser positivas.'))
            allocations.append((line, matching))
        for target in targets:
            assigned = lines.filtered(lambda line: line.target_package_id == target)
            if target.box_count != round(sum(assigned.mapped('excel_target_boxes'))):
                raise ValidationError(_('El número de cajas de destino cambió.'))
            capacity = target.step_packaging_id.step_boxes_per_pallet if (
                target.step_packaging_id and 'step_boxes_per_pallet' in target.step_packaging_id._fields) else 0
            capacity = capacity or target.package_type_id.step_export_boxes_per_pallet
            if capacity and sum(assigned.mapped('excel_target_boxes')) > capacity:
                raise ValidationError(_('Las cajas superan la capacidad del pallet %s.') % target.name)
        for source in sources:
            if any(any(remaining[d.id]) for d in source.step_tag_line_ids) and any(
                    not all(remaining[d.id]) for d in source.step_tag_line_ids):
                raise ValidationError(_('La salida parcial debe mantener un saldo en cada aporte de la tarja.'))
        return locations, allocations, remaining

    def _excel_lot(self, original, product):
        if product.tracking == 'none':
            return self.env['stock.lot']
        if product.tracking != 'lot':
            raise ValidationError(_('La reclasificación no admite números de serie.'))
        name = original.name or '%s-%s' % (self.name, product.id)
        self.env.cr.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,0))',
                            [f'steps-reception-lot:{self.company_id.id}:{product.id}:{name}'])
        lots = self.env['stock.lot'].search([('product_id', '=', product.id), ('name', '=', name),
                                            ('company_id', 'in', [False, self.company_id.id])])
        if len(lots) > 1 or lots and lots.company_id != self.company_id:
            raise ValidationError(_('El lote de destino es ambiguo.'))
        return lots or self.env['stock.lot'].create({'product_id': product.id, 'name': name,
                                                    'company_id': self.company_id.id})

    def _excel_move_stock(self, warehouse, product, quantity, source, destination, package, target,
                          lot, owner, price=None):
        values = {'name': product.display_name, 'product_id': product.id,
                  'product_uom_qty': quantity, 'product_uom': product.uom_id.id,
                  'location_id': source.id, 'location_dest_id': destination.id}
        if price is not None:
            values['price_unit'] = price
        picking = self.env['stock.picking'].create({
            'picking_type_id': warehouse.int_type_id.id, 'company_id': self.company_id.id,
            'origin': self.name, 'location_id': source.id, 'location_dest_id': destination.id,
            'move_ids': [(0, 0, values)],
        })
        picking.action_confirm()
        picking.do_unreserve()
        self.env['stock.move.line'].create({
            'move_id': picking.move_ids.id, 'picking_id': picking.id, 'product_id': product.id,
            'product_uom_id': product.uom_id.id, 'quantity': quantity, 'location_id': source.id,
            'location_dest_id': destination.id, 'package_id': package.id if package else False,
            'result_package_id': target.id if target else False, 'lot_id': lot.id,
            'owner_id': owner.id,
        })
        picking.button_validate()
        if picking.state != 'done':
            raise ValidationError(_('No se pudo completar el traslado de repaletizado.'))
        return picking

    def _excel_transfer(self, warehouse, location, line, quant):
        product = line.excel_target_product_id
        target = line.target_package_id
        if product == quant.product_id and not float_compare(
                line.excel_target_quantity, line.quantity, precision_rounding=product.uom_id.rounding):
            picking = self._excel_move_stock(warehouse, product, line.quantity, location, location,
                line.source_package_id, target, quant.lot_id, quant.owner_id)
            return picking, quant.lot_id, False
        production = self.env['stock.location'].search([
            ('company_id', '=', self.company_id.id), ('usage', '=', 'production')], limit=1)
        if not production:
            raise ValidationError(_('Configure la ubicación de producción de la empresa.'))
        owner = quant.owner_id
        lot = quant.lot_id if product == quant.product_id else self._excel_lot(quant.lot_id, product)
        outgoing = self._excel_move_stock(warehouse, quant.product_id, line.quantity, location, production,
            line.source_package_id, False, quant.lot_id, owner)
        value = -sum(outgoing.move_ids.sudo().stock_valuation_layer_ids.mapped('value'))
        # A paired native incoming move uses the exact value taken out of stock.
        # Third-party fruit retains its owner and produces no valuation layer.
        picking = self._excel_move_stock(warehouse, product, line.excel_target_quantity, production, location,
            False, target, lot, owner, price=value / line.excel_target_quantity)
        incoming_value = sum(picking.move_ids.sudo().stock_valuation_layer_ids.mapped('value'))
        if not self.company_id.currency_id.is_zero(value - incoming_value):
            raise ValidationError(_('La reclasificación de %s no conserva el costo de origen. Revise el método de valoración del producto de destino.') % target.name)
        return outgoing | picking, lot, True

    def _excel_validate(self):
        self._lock_material_repack()
        location, allocations, remaining = self._excel_stock()
        warehouse = location.warehouse_id or self.env['stock.warehouse'].search([
            ('company_id', '=', self.company_id.id)], limit=1)
        if not warehouse:
            raise ValidationError(_('Configure una bodega para repaletizar.'))
        pickings = self.env['stock.picking']
        converted = self.env['stock.picking']
        details = defaultdict(list)
        for line, quant in allocations:
            picking, lot, conversion = self._excel_transfer(warehouse, location, line, quant)
            pickings |= picking
            if conversion:
                converted |= picking
            details[line.target_package_id].append((0, 0, {
                'source_package_id': line.source_package_id.id, 'producer_id': line.producer_id.id,
                'product_id': line.excel_target_product_id.id, 'lot_id': lot.id,
                'quantity': line.excel_target_quantity, 'boxes': line.excel_target_boxes, 'kilos': line.kilos,
            }))
        for target, rows in details.items():
            target.write({'step_tag_line_ids': rows})
            target.action_step_validate_tag()
        for source in self.source_tag_ids:
            source.quant_ids.invalidate_recordset()
            expected = defaultdict(float)
            actual = defaultdict(float)
            for detail in source.step_tag_line_ids:
                expected[(detail.product_id, detail.lot_id)] += remaining[detail.id][0]
            for quant in source.quant_ids:
                actual[(quant.product_id, quant.lot_id)] += quant.quantity
            if any(float_compare(actual[key], expected[key], precision_rounding=key[0].uom_id.rounding)
                   for key in expected.keys() | actual.keys()):
                raise ValidationError(_('El movimiento no dejó el saldo previsto en la tarja %s.') % source.name)
            if any(any(remaining[d.id]) for d in source.step_tag_line_ids):
                source._excel_reduce_balance(remaining)
            else:
                source.write({'step_tag_state': 'repalletized'})
        self.write({'state': 'done', 'picking_id': pickings[0].id,
                    'excel_conversion_picking_ids': [(6, 0, ((pickings - pickings[:1]) | converted).ids)]})

    def action_validate(self):
        with self.env.cr.savepoint():
            imported = self.filtered('excel_folio')
            other = self - imported
            if other:
                super(Repack, other).action_validate()
            for repack in imported:
                repack.check_access('write')
                repack.with_context(_repack_excel=IMPORT)._excel_validate()
        return True


class RepackLine(models.Model):
    _inherit = 'step.packing.repack.line'

    excel_source_detail_id = fields.Many2one('step.fruit.package.line', readonly=True, copy=False, ondelete='restrict')
    excel_target_product_id = fields.Many2one('product.product', string='Producto destino', readonly=True, copy=False)
    excel_target_boxes = fields.Float('Cajas destino', readonly=True, copy=False, digits='Product Unit of Measure')
    excel_target_quantity = fields.Float('Cantidad destino', readonly=True, copy=False, digits='Product Unit of Measure')

    @api.model_create_multi
    def create(self, vals_list):
        if self.env.context.get('_repack_excel') is not IMPORT and any(
                self.env['step.packing.repack'].browse(vals.get('repack_id')).excel_folio
                or any(key.startswith('excel_') for key in vals) for vals in vals_list):
            raise UserError(_('Use la importación de repaletizados por Excel.'))
        return super().create(vals_list)

    def write(self, vals):
        if self.env.context.get('_repack_excel') is not IMPORT and (
                any(self.repack_id.mapped('excel_folio')) or any(key.startswith('excel_') for key in vals)):
            raise UserError(_('La distribución importada conserva su trazabilidad.'))
        return super().write(vals)

    def unlink(self):
        if self.env.context.get('_repack_excel') is not IMPORT and any(self.repack_id.mapped('excel_folio')):
            raise UserError(_('Elimine el repaletizado completo para descartar la carga.'))
        return super().unlink()


class RepackSourcePackage(models.Model):
    _inherit = 'stock.quant.package'

    excel_original_boxes = fields.Float('Cajas originales', compute='_compute_excel_original', digits='Product Unit of Measure')
    excel_original_kilos = fields.Float('Kilos originales', compute='_compute_excel_original', digits='Stock Weight')

    @api.depends('step_tag_line_ids.boxes', 'step_tag_line_ids.kilos',
                 'step_tag_line_ids.excel_initial_boxes', 'step_tag_line_ids.excel_initial_kilos')
    def _compute_excel_original(self):
        for tag in self:
            tag.excel_original_boxes = sum(d.excel_initial_boxes or d.boxes for d in tag.step_tag_line_ids)
            tag.excel_original_kilos = sum(d.excel_initial_kilos or d.kilos for d in tag.step_tag_line_ids)

    def _excel_reduce_balance(self, remaining):
        self.ensure_one()
        self.check_access('write')
        if self.env.context.get('_repack_excel') is not IMPORT or self.step_tag_state != 'validated':
            raise AccessError(_('Use la validación de repaletizado por Excel.'))
        # Run the normal package access checks and retain its validated state.
        self.write({'step_tag_state': 'validated'})
        for detail in self.step_tag_line_ids:
            detail._excel_reduce_balance(remaining[detail.id])
        # Only the stock-backed physical box count changes. The folio, state,
        # receipt and production relationships remain the original records.
        return super(StockQuantPackage, self).write({'box_count': round(sum(self.step_tag_line_ids.mapped('boxes')))})


class RepackSourceDetail(models.Model):
    _inherit = 'step.fruit.package.line'

    excel_initial_quantity = fields.Float('Cantidad original', readonly=True, copy=False, digits='Product Unit of Measure')
    excel_initial_boxes = fields.Float('Cajas originales', readonly=True, copy=False, digits='Product Unit of Measure')
    excel_initial_kilos = fields.Float('Kilos originales', readonly=True, copy=False, digits='Stock Weight')

    @api.model_create_multi
    def create(self, vals_list):
        if any({'excel_initial_quantity', 'excel_initial_boxes', 'excel_initial_kilos'} & vals.keys() for vals in vals_list):
            raise AccessError(_('Los saldos originales se registran al validar el repaletizado.'))
        return super().create(vals_list)

    def write(self, vals):
        if {'excel_initial_quantity', 'excel_initial_boxes', 'excel_initial_kilos'} & vals.keys():
            raise AccessError(_('Los saldos originales se conservan.'))
        return super().write(vals)

    def _excel_reduce_balance(self, remaining):
        self.ensure_one()
        self.check_access('write')
        if (self.env.context.get('_repack_excel') is not IMPORT or self.package_id.step_tag_state != 'validated'
                or min(remaining) <= 0):
            raise AccessError(_('Use la validación de repaletizado por Excel.'))
        vals = dict(zip(('quantity', 'boxes', 'kilos'), remaining))
        if not self.excel_initial_quantity:
            vals.update(excel_initial_quantity=self.quantity, excel_initial_boxes=self.boxes,
                        excel_initial_kilos=self.kilos)
        # The stock movement and all checks have already succeeded. Use the
        # ORM for the balance only, bypassing the ordinary immutable-tag guard.
        return super(StepFruitPackageLine, self).write(vals)


class RepackSourceProduction(models.Model):
    _inherit = 'step.packing.production'

    @api.depends('step_packing_output_tag_ids.step_tag_line_ids.excel_initial_kilos')
    def _compute_packing_balance(self):
        super()._compute_packing_balance()
        result_fields = {
            'export': 'step_packing_export_kg', 'commercial': 'step_packing_commercial_kg',
            'precaliber': 'step_packing_precaliber_kg', 'waste': 'step_packing_waste_kg',
        }
        for order in self:
            for tag in order.step_packing_output_tag_ids:
                difference = tag.excel_original_kilos - tag.step_actual_kg
                field = result_fields.get(tag.step_packing_result)
                if field and difference:
                    order[field] += difference
                    order.step_packing_loss_kg -= difference

    @api.depends('step_packing_output_tag_ids.step_tag_line_ids.excel_initial_kilos')
    def _compute_fruit_metrics(self):
        super()._compute_fruit_metrics()
        for order in self.filtered(lambda row: any(row.step_packing_output_tag_ids.step_tag_line_ids.mapped('excel_initial_kilos'))):
            tags = order.step_packing_output_tag_ids
            large = tags.filtered(lambda tag: tag.step_packing_result == 'export' and tag.fruit_caliber_id.step_2j_plus)
            order.caliber_2j_percent = (sum(large.mapped('excel_original_kilos')) / order.step_packing_export_kg * 100
                                        if order.step_packing_export_kg else 0)
            groups = defaultdict(float)
            labels = {'export': _('Exportación'), 'commercial': _('Comercial'), 'precaliber': _('Precalibre'), 'waste': _('Desecho')}
            for tag in tags:
                groups[labels.get(tag.step_packing_result, _('Sin clasificar')), tag.fruit_caliber_id.display_name or _('Sin calibre')] += tag.excel_original_kilos
            rows = ['<tr><td>%s</td><td>%s</td><td>%.3f</td></tr>' % (escape(result), escape(caliber), kilos)
                    for (result, caliber), kilos in sorted(groups.items())]
            order.caliber_breakdown = '<table class="table table-sm"><thead><tr><th>Resultado</th><th>Calibre</th><th>Kilos</th></tr></thead><tbody>%s</tbody></table>' % ''.join(rows)
