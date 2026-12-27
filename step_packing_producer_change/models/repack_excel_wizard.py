"""Review the workbook against live masters and create native repalletization drafts."""
import base64
import binascii
import hashlib
import json
from zipfile import BadZipFile

from odoo import _, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.tools.float_utils import float_compare, float_round
from openpyxl.utils.exceptions import InvalidFileException

from .repack_excel import IMPORT
from .repack_excel_reader import read_groups, normalized


class RepackExcel(models.TransientModel):
    _name = 'step.packing.repack.excel'
    _description = 'Importar repaletizado por Excel'

    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company, readonly=True)
    file = fields.Binary('Planilla Excel', required=True, attachment=False)
    filename = fields.Char()
    process_type_id = fields.Many2one('step.packing.process.type', string='Tipo de proceso alternativo',
        domain="[('step_category','=','correction'),('company_id','in',[False,company_id])]")
    packing_partner_id = fields.Many2one('res.partner', string='Packing alternativo')
    packing_line_id = fields.Many2one('step.packing.line', string='Línea alternativa',
        domain="[('company_id','in',[False,company_id])]")
    preview = fields.Text('Resultado de revisión', readonly=True)

    def _groups(self):
        self.ensure_one()
        if self.company_id != self.env.company:
            raise AccessError(_('Active la empresa de origen de la carga.'))
        if not self.file or not (self.filename or '').lower().endswith('.xlsx'):
            raise UserError(_('Seleccione una planilla .xlsx.'))
        try:
            return read_groups(base64.b64decode(self.file, validate=True))
        except (ValueError, binascii.Error, BadZipFile, InvalidFileException) as err:
            raise UserError(_('No se pudo leer la planilla: %s') % err) from None

    @staticmethod
    def _matches(record, value, keys):
        return bool(record) and any(normalized(record[key]) == normalized(value) for key in keys if key in record._fields)

    def _master(self, model, value, label, domain, keys=('name',), fallback=False):
        records = self.env[model].search(domain)
        matches = records.filtered(lambda record: self._matches(record, value, keys)) if value else records.browse()
        if len(matches) == 1:
            return matches
        if fallback and fallback in records:
            return fallback
        raise UserError(_('%(label)s «%(value)s»: seleccione el registro correcto del maestro para la empresa activa.',
                          label=label, value=value or ''))

    def _source(self, row, folio, attributes):
        tag = self.env['stock.quant.package'].search([
            ('is_fruit_tag', '=', True), ('company_id', '=', self.company_id.id),
            ('name', '=', folio)])
        if len(tag) != 1 or tag.step_tag_state != 'validated' or not tag.step_tag_line_ids:
            raise UserError(_('Fila %(row)s: tarja %(folio)s inexistente, ambigua o sin detalle vigente.',
                              row=row, folio=folio))
        if attributes[6] and attributes[6].upper() != tag.step_tag_kind:
            raise UserError(_('Fila %s: el tipo de tarja que sale no coincide.') % row)
        checks = [(7, tag.commercial_producer_id or tag.step_tag_line_ids.producer_id, ('name', 'ref')),
                  (8, tag.step_tag_line_ids.product_id, ('name', 'default_code', 'display_name')),
                  (9, tag.step_packaging_id, ('name', 'barcode', 'display_name')),
                  (10, tag.fruit_caliber_id, ('name', 'display_name'))]
        for index, records, keys in checks:
            if attributes[index] and (not records or any(not self._matches(r, attributes[index], keys) for r in records)):
                raise UserError(_('Fila %s: los datos de salida no coinciden con la tarja vigente.') % row)
        return tag

    def _take_source(self, row, tag, attributes, balances):
        """Allocate a proportional share of each producer/lot from the live balance."""
        details = tag.step_tag_line_ids
        for detail in details:
            balances.setdefault(detail.id, (detail.quantity, detail.boxes, detail.kilos))
        total_boxes = sum(balances[d.id][1] for d in details)
        total_kilos = sum(balances[d.id][2] for d in details)
        box_digits = self.env['decimal.precision'].precision_get('Product Unit of Measure')
        kg_digits = self.env['decimal.precision'].precision_get('Stock Weight')
        requested_boxes, requested_kilos = attributes[11], attributes[12]
        if not total_boxes or not total_kilos:
            raise UserError(_('Fila %s: la tarja no tiene saldo disponible.') % row)
        if requested_boxes is not None:
            fraction = requested_boxes / total_boxes
        elif requested_kilos is not None:
            fraction = requested_kilos / total_kilos
        else:
            fraction = 1.0
        if fraction <= 0 or fraction > 1 and not (
                requested_boxes is not None and not float_compare(requested_boxes, total_boxes, precision_digits=box_digits)
                or requested_boxes is None and not float_compare(requested_kilos, total_kilos, precision_digits=kg_digits)):
            raise UserError(_('Fila %s: las cajas o kilos superan el saldo de la tarja.') % row)
        fraction = min(fraction, 1.0)
        allocations = []
        for detail in details:
            quantity, boxes, kilos = balances[detail.id]
            if not quantity and not boxes and not kilos:
                continue
            if min(quantity, boxes, kilos) <= 0:
                raise UserError(_('Fila %s: el detalle no tiene un saldo proporcional válido.') % row)
            uom = detail.product_id.uom_id
            if fraction == 1.0:
                taken = (quantity, boxes, kilos)
            else:
                taken = (float_round(quantity * fraction, precision_rounding=uom.rounding),
                         float_round(boxes * fraction, precision_digits=box_digits),
                         float_round(kilos * fraction, precision_digits=kg_digits))
                if float_compare(taken[0], quantity * fraction, precision_digits=box_digits):
                    raise UserError(_('Fila %s: la salida parcial no respeta la unidad de inventario.') % row)
                if min(taken) <= 0 or any(value >= balance for value, balance in zip(taken, (quantity, boxes, kilos))):
                    raise UserError(_('Fila %s: cada aporte y su saldo deben conservar cajas, kilos y cantidad positivos.') % row)
            balances[detail.id] = tuple(balance - value for balance, value in zip((quantity, boxes, kilos), taken))
            allocations.append((detail, *taken))
        for requested, actual, digits in (
                (requested_boxes, sum(a[2] for a in allocations), box_digits),
                (requested_kilos, sum(a[3] for a in allocations), kg_digits)):
            if requested is not None and float_compare(requested, actual, precision_digits=digits):
                raise UserError(_('Fila %s: indique cajas y kilos proporcionales al saldo de la tarja.') % row)
        return allocations

    def _target(self, folio, data, process, balances):
        sources = self.env['stock.quant.package']
        allocations = []
        for row, source, attributes in data['sources']:
            tag = self._source(row, source, attributes)
            sources |= tag
            allocations.extend(self._take_source(row, tag, attributes, balances))
        details = self.env['step.fruit.package.line'].browse([a[0].id for a in allocations])
        first = sources[0]
        attributes = data['attributes']
        if any(any(tag[field] != first[field] for field in ('especie_id','variedad_id','fruit_type'))
               for tag in sources):
            raise UserError(_('La tarja %s mezcla especie, variedad o tipo de fruta.') % folio)
        kilos = sum(a[3] for a in allocations)
        if 20 in attributes and float_compare(kilos, attributes[20], precision_digits=3):
            raise UserError(_('La tarja %s debe conservar los kilos de origen. Las diferencias requieren un proceso.') % folio)
        source_boxes = sum(a[2] for a in allocations)
        boxes = attributes.get(19, source_boxes)
        if boxes <= 0 or kilos <= 0:
            raise UserError(_('La tarja %s requiere cajas y kilos positivos.') % folio)
        kind = attributes.get(14, first.step_tag_kind).upper()
        if kind not in ('C', 'E', 'N') or any(kind != s.step_tag_kind and (s.step_tag_kind, kind) != ('C','E') for s in sources):
            raise UserError(_('La tarja %s debe conservar su tipo o convertir C en E.') % folio)
        product = details.product_id
        if attributes.get(16):
            product = self._master('product.product', attributes[16], 'Producto', [('is_storable', '=', True)],
                                   ('name', 'default_code', 'display_name'))
        if len(product) != 1:
            raise UserError(_('Indique un producto de destino único para la tarja %s.') % folio)
        packaging = sources.step_packaging_id
        if attributes.get(17):
            packaging = self._master('product.packaging', attributes[17], 'Embalaje',
                [('product_id', '=', product.id)], ('name', 'barcode', 'display_name'))
        elif len({s.step_packaging_id.id for s in sources}) > 1:
            raise UserError(_('Indique el embalaje de destino para la tarja %s.') % folio)
        if packaging and packaging.product_id != product:
            raise UserError(_('Indique el embalaje correspondiente al producto de destino de %s.') % folio)
        if kind == 'E' and first.step_tag_kind == 'C' and not packaging:
            raise UserError(_('Indique el embalaje de exportación para %s.') % folio)
        caliber = sources.fruit_caliber_id
        if attributes.get(18):
            caliber = self._master('step.management.fruit.caliber', attributes[18], 'Calibre', [], ('name', 'display_name'))
        elif len({s.fruit_caliber_id.id for s in sources}) > 1:
            raise UserError(_('Indique el calibre de destino para la tarja %s.') % folio)
        producer = sources.commercial_producer_id
        if attributes.get(15):
            selected = self._master('res.partner', attributes[15], 'Productor', [('is_productor','=',True),
                ('company_id','in',[False,self.company_id.id])], ('name','ref'))
            original = {(s.commercial_producer_id or s.step_producer_id).id for s in sources}
            if original != {selected.id} or process.changes_commercial_producer:
                producer = selected
                if not process.changes_commercial_producer:
                    raise UserError(_('El cambio de productor de %s requiere el tipo Cambio Productor.') % folio)
        elif len({s.commercial_producer_id.id for s in sources}) > 1:
            raise UserError(_('Indique el productor comercial de destino de %s.') % folio)
        if process.changes_commercial_producer and not producer:
            producer = details.producer_id
            if len(producer) != 1:
                raise UserError(_('Indique un productor comercial único para %s.') % folio)
        common = ('especie_id', 'variedad_id', 'fruit_type', 'fruit_quality_id', 'fruit_category_id', 'label', 'package_type_id')
        values = {field: first[field].id if first._fields[field].type == 'many2one' else first[field] for field in common}
        for field in ('fruit_quality_id', 'fruit_category_id', 'label', 'package_type_id'):
            if any(s[field] != first[field] for s in sources):
                raise UserError(_('Las tarjas de %s deben compartir calidad, categoría, etiqueta y tipo de pallet.') % folio)
        values.update(name=folio, is_fruit_tag=True, step_tag_kind=kind, step_tag_state='created',
            step_packing_result='export' if kind == 'E' else first.step_packing_result,
            step_packaging_id=packaging.id, fruit_caliber_id=caliber.id, commercial_producer_id=producer.id,
            step_producer_id=details.producer_id[:1].id, fundo_id=first.fundo_id.id, box_count=round(boxes),
            company_id=self.company_id.id)
        if not float_compare(boxes, source_boxes, precision_digits=3):
            box_allocations = [a[2] for a in allocations]
        else:
            box_allocations = []
            total = assigned = 0.0
            for detail, source_qty, taken_boxes, taken_kilos in allocations:
                total += taken_kilos
                allocated = float_round(boxes * total / kilos, precision_digits=3)
                box_allocations.append(allocated - assigned)
                assigned = allocated
        kg_unit = self.env.ref('uom.product_uom_kgm')
        unit_category = self.env.ref('uom.product_uom_categ_unit')
        lines = []
        for (detail, source_qty, taken_boxes, taken_kilos), target_boxes in zip(allocations, box_allocations):
            if detail.product_id == product:
                quantity = (source_qty * target_boxes / taken_boxes
                            if product.uom_id.category_id == unit_category else source_qty)
            elif product.uom_id.category_id == kg_unit.category_id:
                quantity = kg_unit._compute_quantity(taken_kilos, product.uom_id, round=False)
            elif product.uom_id.category_id == unit_category:
                quantity = target_boxes
            else:
                raise UserError(_('La unidad del producto %s debe expresar cajas o peso.') % product.display_name)
            if target_boxes <= 0 or quantity <= 0 or float_compare(quantity,
                    float_round(quantity, precision_rounding=product.uom_id.rounding), precision_digits=4):
                raise UserError(_('La distribución de %s no respeta la unidad de inventario del producto.') % folio)
            lines.append({'source_package_id': detail.package_id.id, 'producer_id': detail.producer_id.id,
                'product_id': detail.product_id.id, 'quantity': source_qty, 'boxes': taken_boxes, 'kilos': taken_kilos,
                'excel_source_detail_id': detail.id, 'excel_target_product_id': product.id,
                'excel_target_boxes': target_boxes, 'excel_target_quantity': quantity})
        return values, lines

    def _prepare(self):
        groups = self._groups()
        prepared = []
        balances = {}
        repacks = self.env['step.packing.repack']
        for folio, group in groups.items():
            header = group['header']
            if not header.get(1):
                raise UserError(_('Indique la fecha de proceso para el folio %s.') % folio)
            process = self._master('step.packing.process.type', header.get(2), 'Tipo de repaletizaje',
                [('step_category','=','correction'), ('company_id','in',[False,self.company_id.id])], fallback=self.process_type_id)
            plant = self._master('res.partner', header.get(3), 'Packing',
                [('company_id','in',[False,self.company_id.id])], ('name','ref'), self.packing_partner_id)
            line = self._master('step.packing.line', header.get(4), 'Línea',
                [('company_id','in',[False,self.company_id.id])], fallback=self.packing_line_id)
            digest = hashlib.sha256(json.dumps([group, process.id, plant.id, line.id], sort_keys=True).encode()).hexdigest()
            existing = repacks.search([('excel_folio','=',folio),('company_id','=',self.company_id.id)])
            if existing:
                if existing.excel_digest != digest:
                    raise UserError(_('El folio %s ya se importó con otra distribución.') % folio)
                prepared.append((existing, {}, []))
                continue
            values = dict(excel_folio=folio, excel_digest=digest, date=header[1], process_type_id=process.id,
                          packing_partner_id=plant.id, packing_line_id=line.id, company_id=self.company_id.id)
            targets = []
            for name, data in group['targets'].items():
                if self.env['stock.quant.package'].search_count([('name','=',name),('is_fruit_tag','=',True),
                       ('company_id','=',self.company_id.id),('step_tag_state','!=','void')], limit=1):
                    raise UserError(_('La tarja de destino %s ya existe.') % name)
                targets.append(self._target(name, data, process, balances))
            prepared.append((repacks.browse(), values, targets))
        return prepared

    def action_preview(self):
        documents = self._prepare()
        self.preview = '\n'.join(
            _('Folio %(folio)s · %(targets)s pallets · %(boxes)s cajas · %(kilos)s kilos',
                folio=values['excel_folio'], targets=len(targets),
                boxes=sum(r['excel_target_boxes'] for _, lines in targets for r in lines),
                kilos=sum(r['kilos'] for _, lines in targets for r in lines))
            if not existing else _('Folio %s ya importado') % existing.excel_folio
            for existing, values, targets in documents)
        by_source = {}
        for existing, values, targets in documents:
            for tag_values, lines in targets:
                for row in lines:
                    amounts = by_source.setdefault(row['source_package_id'], [0.0, 0.0])
                    amounts[0] += row['boxes']
                    amounts[1] += row['kilos']
        for source_id, (boxes, kilos) in by_source.items():
            source = self.env['stock.quant.package'].browse(source_id)
            self.preview += '\n' + _('Tarja %(folio)s · saldo previsto: %(boxes)s cajas · %(kilos)s kilos',
                folio=source.name, boxes=round(source.step_actual_boxes - boxes, 3),
                kilos=round(source.step_actual_kg - kilos, 3))
        return {'type':'ir.actions.act_window','res_model':self._name,'res_id':self.id,'view_mode':'form','target':'new'}

    def action_import(self):
        self.ensure_one()
        self.env.cr.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,0))',
                            [f'steps-repack-excel:{self.company_id.id}'])
        records = self.env['step.packing.repack'].with_context(_repack_excel=IMPORT)
        with self.env.cr.savepoint():
            for existing, values, targets in self._prepare():
                if existing:
                    records |= existing
                    continue
                distribution = []
                for tag_values, rows in targets:
                    target = self.env['stock.quant.package'].create(dict(tag_values, step_packing_line_id=values['packing_line_id']))
                    for row in rows:
                        distribution.append((0, 0, dict(row, target_package_id=target.id)))
                repack = records.create(dict(values, line_ids=distribution))
                repack._excel_stock()
                records |= repack
        action = self.env.ref('step_packing_operations.action_packing_repack').read()[0]
        action['domain'] = [('id','in',records.ids)]
        if len(records) == 1:
            action.update(res_id=records.id, views=[(False,'form')])
        return action
