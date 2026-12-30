from collections import defaultdict
from datetime import datetime
from itertools import groupby
import re

from odoo import _, api, Command, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.tools.float_utils import float_compare, float_round

from .external_reception import _SELECTIONS, excel_number, header_key, normalized, open_excel, reference
from .external_multitag import IMPORT


_COMMERCIAL = 'fruta iqf mermas bajo calibre'
_YIELD = 'rendimiento'
_OVERWEIGHT = {'excedente de fruta por deshidratacion', 'sobre peso'}
_COMMERCIAL_YIELD = 'fruta comercial iqf'
_DETAILED_RESULTS = {'2': 'commercial', '3': 'waste'}
_RESULT_YIELD = {'commercial': _COMMERCIAL_YIELD, 'waste': 'desecho'}
_DETAIL_COLUMNS = {'folio pallet': 'tag', 'embalaje': 'packaging', 'kg bruto': 'gross_kilos'}
_REQUIRED_SECTIONS = {
    'fruta procesada': 'Fruta procesada',
    'fruta embalada': 'Fruta embalada',
}
_COLUMN_LABELS = {
    'n op': 'N.º OP', 'n guia': 'N.º guía', 'n lote': 'N.º lote',
    'linea op': 'Línea OP', 'linea': 'Línea', 'f embalaje': 'F. Embalaje',
    'kg embalado': 'KG Embalado', 'kg de exportacion': 'KG de Exportación',
}
_SECTIONS = {
    'fruta procesada': {
        'n op': 'folio', 'n guia': 'guide', 'n lote': 'tag', 'linea op': 'line',
        'productor': 'producer', 'especie': 'species', 'variedad': 'variety',
        'concepto fruta': 'fruit_type', 'kilos': 'kilos', 'cant bandejas': 'boxes',
    },
    'fruta embalada': {
        'n op': 'folio', 'folio pallet': 'tag', 'f embalaje': 'date', 'linea': 'line',
        'productor': 'producer', 'especie': 'species', 'variedad': 'variety',
        'concepto fruta': 'fruit_type', 'embalaje': 'packaging', 'tipo': 'kind',
        'cant cajas': 'boxes', 'kg embalado': 'kilos', 'kg de exportacion': 'export_kilos',
        'calibre': 'caliber', 'referencia': 'reference',
    },
    _COMMERCIAL: {
        'tipo': 'kind', 'n op': 'folio', 'linea': 'line', 'productor': 'producer',
        'especie': 'species', 'variedad': 'variety', 'n bandejas': 'boxes', 'kg neto': 'kilos',
    },
    _YIELD: {'descripcion': 'concept', 'kilos': 'kilos'},
}


def _excel_row_ranges(rows):
    numbers = sorted(row['number'] for row in rows)
    ranges = []
    for _, run in groupby(enumerate(numbers), key=lambda entry: entry[1] - entry[0]):
        consecutive = [number for _, number in run]
        first, last = consecutive[0], consecutive[-1]
        ranges.append(str(first) if first == last else f'{first}–{last}')
    return ', '.join(ranges)


def _packing_date(value):
    if isinstance(value, str):
        value = value.strip()
        value_with_dashes = value.replace('/', '-')
        if re.fullmatch(r'\d{1,2}-\d{1,2}-\d{4}', value_with_dashes):
            return datetime.strptime(value_with_dashes, '%d-%m-%Y').date()
    return fields.Date.to_date(value)


def process_rows(file, filename):
    workbook = open_excel(file, filename)
    grouped = defaultdict(lambda: defaultdict(list))
    invalid_headers = {}
    yield_kilos = {}
    detailed = False
    try:
        sheet = workbook.worksheets[0]
        if sheet.max_row and sheet.max_row > 10050:
            raise UserError(_('Importe hasta 10.000 filas de procesos por archivo.'))
        section = None
        columns = {}
        for number, cells in enumerate(sheet.iter_rows(max_row=min(sheet.max_row or 10050, 10050),
                                                       max_col=40, values_only=True), 1):
            heading = header_key(cells[0])
            if heading.startswith('fruta iqf'):
                heading = _COMMERCIAL
            if any(normalized(cell).startswith('>>> total') for cell in cells):
                section = None
                continue
            if heading in _SECTIONS or (section != _YIELD and any(header_key(cell) == _YIELD for cell in cells)):
                section, columns = heading if heading in _SECTIONS else _YIELD, {}
            if not section or not any(cells):
                continue
            if not columns:
                headers = [header_key(value) for value in cells]
                expected = _SECTIONS[section]
                missing = [key for key in expected if key not in headers]
                repeated = [key for key in expected if headers.count(key) > 1]
                if not (missing or repeated):
                    if section == _COMMERCIAL and any(key in headers for key in ('folio pallet', 'embalaje')):
                        if any(headers.count(key) != 1 for key in _DETAIL_COLUMNS):
                            raise UserError(_('Fila %s de Fruta IQF / Merma. Incluya una columna de Folio pallet, Embalaje y KG Bruto.', number))
                        expected = {**expected, **_DETAIL_COLUMNS}
                        detailed = True
                    columns = {target: headers.index(key) for key, target in expected.items()}
                    invalid_headers.pop(section, None)
                elif section in _REQUIRED_SECTIONS and 'n op' in headers:
                    invalid_headers[section] = (number, missing, repeated)
                continue
            row = {key: cells[index] for key, index in columns.items()}
            if section == _YIELD:
                concept = header_key(row['concept'])
                if concept == 'sobrepeso':
                    concept = 'sobre peso'
                if concept in _OVERWEIGHT or concept in _RESULT_YIELD.values():
                    try:
                        if concept in yield_kilos:
                            raise ValueError
                        yield_kilos[concept] = excel_number(row['kilos'] or 0)
                    except (TypeError, ValueError) as error:
                        raise UserError(_('Fila %s. Revise el valor o la repetición del concepto de rendimiento.', number)) from error
                continue
            required = set(columns) - {'reference'}
            if any(not reference(row[key]) for key in required):
                raise UserError(_('Fila %s. Complete los datos de la tarja o pallet.', number))
            for key in ('folio', 'line', 'tag'):
                if key in row:
                    row[key] = reference(row[key])
            try:
                boxes, kilos = excel_number(row['boxes']), excel_number(row['kilos'])
                if not boxes.is_integer() or boxes <= 0 or kilos <= 0:
                    raise ValueError
                if section == _COMMERCIAL:
                    if 'tag' in row:
                        row['result'] = _DETAILED_RESULTS.get(reference(row['kind']))
                        row['gross_kilos'] = excel_number(row['gross_kilos'])
                        if not row['result'] or row['gross_kilos'] < kilos:
                            raise ValueError
                    else:
                        row['result'] = 'commercial'
                if section == 'fruta embalada':
                    row['export_kilos'] = excel_number(row['export_kilos'])
                    if row['export_kilos'] <= 0 or header_key(row['kind']) != 'pallet':
                        raise ValueError
            except (TypeError, ValueError) as error:
                raise UserError(_('Fila %s. Revise el tipo, las cajas o bandejas y los kilos.', number)) from error
            if section == 'fruta embalada':
                try:
                    row['date'] = _packing_date(row['date'])
                except (TypeError, ValueError) as error:
                    raise UserError(_('Fila %s de Fruta embalada. Revise F. Embalaje. Use una fecha válida como 20-11-2026.',
                                      number)) from error
            row.update(number=number, boxes=int(boxes), kilos=kilos)
            grouped[row['folio'], row['line']][section].append(row)
    finally:
        workbook.close()
    incomplete = []
    missing_sections = set(_REQUIRED_SECTIONS) if not grouped else set()
    for (folio, line), group in grouped.items():
        absent = [section for section in _REQUIRED_SECTIONS if not group.get(section)]
        if not absent:
            continue
        rows = _excel_row_ranges(row for section_rows in group.values() for row in section_rows)
        for section in absent:
            incomplete.append(_('OP %(folio)s, línea %(line)s, filas %(rows)s del Excel. Faltan registros de %(section)s.',
                                folio=folio, line=line, rows=rows, section=_REQUIRED_SECTIONS[section]))
        missing_sections.update(absent)
    if not grouped:
        incomplete.append(_('No se encontraron filas de procesos. Revise las secciones Fruta procesada y Fruta embalada.'))
    for section, (number, missing, repeated) in invalid_headers.items():
        if section not in missing_sections:
            continue
        label = _REQUIRED_SECTIONS[section]
        if missing:
            incomplete.append(_('Fila %(row)s del Excel, encabezado de %(section)s. Faltan columnas requeridas (%(columns)s).',
                                row=number, section=label,
                                columns=', '.join(_COLUMN_LABELS.get(key, key.capitalize()) for key in missing)))
        if repeated:
            incomplete.append(_('Fila %(row)s del Excel, encabezado de %(section)s. Hay columnas repetidas (%(columns)s).',
                                row=number, section=label,
                                columns=', '.join(_COLUMN_LABELS.get(key, key.capitalize()) for key in repeated)))
    if incomplete:
        raise UserError('\n'.join(incomplete))
    non_export = [row for group in grouped.values() for row in group.get(_COMMERCIAL, [])]
    for result, concept in _RESULT_YIELD.items():
        if result == 'waste' and not detailed:
            continue
        rows = [row for row in non_export if row['result'] == result]
        if concept in yield_kilos:
            if float_compare(sum(row['kilos'] for row in rows), yield_kilos[concept], precision_digits=2):
                raise UserError(_('Los kilos netos de las tarjas de %(concept)s deben coincidir con Rendimiento.', concept=concept))
        elif rows and (detailed or any(reference(row['kind']) != '5' for row in rows)):
            raise UserError(_('Incluya %(concept)s en Rendimiento para comprobar los kilos del archivo.', concept=concept))
    overweight = [yield_kilos.get(concept, 0) for concept in _OVERWEIGHT]
    if len(grouped) != 1 and any(overweight):
        raise UserError(_('El sobrepeso de Rendimiento corresponde a todo el archivo. Separe el Excel por OP y línea.'))
    return grouped, sum(overweight)


def _pallet_base(name):
    suffix = re.fullmatch(r'(\d+)-\d+', name)
    return suffix[1] if suffix else name


class ExternalPackingProduction(models.Model):
    _inherit = 'step.packing.production'

    step_external_process_folio = fields.Char(string='OP externa', readonly=True, copy=False, index=True)
    step_external_process_line = fields.Char(string='Línea externa', readonly=True, copy=False)
    step_external_waste_ids = fields.One2many('step.external.packing.waste', 'production_id',
        string='Desecho del Excel', readonly=True, copy=False)
    _sql_constraints = [
        ('external_process_unique', 'unique(company_id, packing_partner_id, date, step_external_process_folio, step_external_process_line)',
         'Esta operación externa y línea ya se importaron para esa fecha y packing.'),
    ]

    @api.depends('step_external_waste_ids.net_kg')
    def _compute_packing_balance(self):
        super()._compute_packing_balance()
        for order in self:
            waste_kg = sum(order.step_external_waste_ids.mapped('net_kg'))
            order.step_packing_waste_kg += waste_kg
            order.step_packing_loss_kg -= waste_kg


class ExternalPackingWaste(models.Model):
    _name = 'step.external.packing.waste'
    _description = 'Detalle de desecho informado en la OT de Packing'
    _check_company_auto = True

    production_id = fields.Many2one('step.packing.production', required=True, ondelete='cascade',
        check_company=True, index=True)
    company_id = fields.Many2one(related='production_id.company_id', store=True)
    name = fields.Char(string='Folio pallet', required=True)
    packaging_id = fields.Many2one('product.packaging', string='Embalaje', required=True, ondelete='restrict')
    boxes = fields.Integer(string='Bandejas', required=True)
    gross_kg = fields.Float(string='Kg brutos', required=True, digits='Stock Weight')
    net_kg = fields.Float(string='Kg netos', required=True, digits='Stock Weight')
    _sql_constraints = [
        ('waste_folio_unique', 'unique(production_id, name)', 'El folio de desecho ya figura en la OT.'),
        ('waste_quantities', 'check(boxes > 0 AND net_kg > 0 AND gross_kg >= net_kg)',
         'Revise las bandejas y los pesos del desecho.'),
    ]

    @api.model_create_multi
    def create(self, vals_list):
        if self.env.context.get('_external_multitag') is not IMPORT:
            raise AccessError(_('El detalle de desecho se registra desde el Excel de Packing.'))
        return super().create(vals_list)


class ExternalPackingOutput(models.Model):
    _inherit = 'stock.quant.package'

    step_external_pallet_reference = fields.Char(string='Referencia del pallet en el Excel', readonly=True, copy=False)
    step_external_pallet_export_kg = fields.Float(string='Kg de exportación informados',
        digits='Stock Weight', readonly=True, copy=False)
    step_external_pallet_folio = fields.Char(string='Folio pallet Excel', readonly=True, copy=False, index=True)
    step_external_pallet_gross_kg = fields.Float(string='Kg brutos informados',
        digits='Stock Weight', readonly=True, copy=False)


class ExternalPackingProcessImport(models.TransientModel):
    _name = 'step.external.packing.process.import'
    _description = 'Importar procesos de Packing por Excel'
    _check_company_auto = True

    company_id = fields.Many2one('res.company', readonly=True, default=lambda self: self.env.company, required=True)
    packing_id = fields.Many2one('res.partner', string='Planta', required=True, check_company=True,
        domain="[('step_export_packing', '=', True)]")
    template_id = fields.Many2one('step.external.fruit.reception.template', string='Plantilla',
        check_company=True, domain="[('company_id', '=', company_id)]")
    line_id = fields.Many2one('step.packing.line', string='Línea de proceso', required=True, check_company=True,
        domain="[('company_id', '=', company_id)]")
    process_type_id = fields.Many2one('step.packing.process.type', string='Tipo de proceso', required=True,
        domain="[('step_category', '=', 'packing')]")
    order_id = fields.Many2one('step.packing.order', string='OP de Odoo', check_company=True,
        domain="[('company_id', '=', company_id), ('state', '=', 'validated')]")
    file = fields.Binary(string='Archivo Excel', required=True, attachment=False)
    filename = fields.Char()
    commercial_product_id = fields.Many2one('product.product', string='Producto de fruta comercial',
        check_company=True,
        domain="[('is_storable', '=', True), ('tracking', '!=', 'serial'), ('uom_id.category_id', '=', weight_category_id)]")
    pallet_type_id = fields.Many2one('stock.package.type', string='Tipo de pallet',
        check_company=True, domain="[('step_export_boxes_per_pallet', '>', 0)]",
        help='Indique el tipo de pallet si la tarja E anterior no tiene capacidad configurada.')
    weight_category_id = fields.Many2one('uom.category', default=lambda self: self.env.ref('uom.product_uom_kgm').category_id)
    has_commercial = fields.Boolean(readonly=True)
    mapping_ids = fields.One2many('step.external.packing.process.mapping', 'wizard_id')
    reviewed = fields.Boolean(readonly=True)
    preview = fields.Char(readonly=True)
    accept_mixed_varieties = fields.Boolean(string='Aceptar mezcla de variedades',
        help='Marque esta opción si se confirmó que las cajas pertenecen al mismo pallet físico.')
    allow_mixed_raw_material = fields.Boolean(
        string='Permitir más de un producto y embalaje en materia prima',
        help='Cada tarja C conserva el producto, el embalaje y el lote de su recepción.',
    )

    @api.model
    def default_get(self, names):
        result = super().default_get(names)
        template = self.env['step.external.fruit.reception.template']._default_for_company()
        if template and 'template_id' in names and not result.get('template_id'):
            result['template_id'] = template.id
            if 'packing_id' in names and not result.get('packing_id'):
                result['packing_id'] = template.packing_id.id
        for field, model, domain in (
            ('line_id', 'step.packing.line', [('company_id', '=', self.env.company.id)]),
            ('process_type_id', 'step.packing.process.type', [('step_category', '=', 'packing')]),
        ):
            if field in names and not result.get(field):
                records = self.env[model].search(domain, limit=2)
                if len(records) == 1:
                    result[field] = records.id
        return result

    @api.onchange('template_id')
    def _onchange_template(self):
        if self.template_id:
            self.packing_id = self.template_id.packing_id
        self._clear_preview()

    @api.onchange('file')
    def _clear_preview(self):
        self.reviewed = False
        self.preview = False
        self.accept_mixed_varieties = False
        self.allow_mixed_raw_material = False
        self.has_commercial = False
        self.mapping_ids = [Command.clear()]

    def _read_process(self):
        groups, overweight = process_rows(self.file, self.filename)
        if len({line for _, line in groups}) != 1:
            raise UserError(_('Separe el archivo por línea para seleccionar la línea de proceso de Odoo.'))
        return groups, overweight

    def action_review(self):
        self.ensure_one()
        groups, overweight = self._read_process()
        outputs = [row for group in groups.values() for row in group['fruta embalada']]
        non_export = [row for group in groups.values() for row in group.get(_COMMERCIAL, [])]
        commercial = [row for row in non_export if row['result'] == 'commercial']
        waste = [row for row in non_export if row['result'] == 'waste']
        existing = {(row.kind, normalized(row.source)): row for row in self.mapping_ids}
        saved = {(row.kind, row.source_key): row for row in self.template_id.alias_ids}
        commands = [Command.clear()]
        masters = self.env['step.external.fruit.reception.import']
        for kind, model, field in (
                ('packaging', 'product.packaging', 'packaging_id'),
                ('caliber', 'step.management.fruit.caliber', 'caliber_id')):
            candidates = masters._masters(model)
            rows = outputs + non_export if kind == 'packaging' else outputs
            sources = {reference(row[kind]) for row in rows if kind in row}
            for source in sorted(sources):
                key = normalized(source)
                previous = existing.get((kind, key)) or saved.get(('process_' + kind, key))
                match = candidates.filtered(lambda item: normalized(item.name) == normalized(source))
                if kind == 'packaging' and not match:
                    match = candidates.filtered(lambda item: key in
                        {normalized(item.product_id.name), normalized(item.product_id.default_code)})
                elif kind == 'caliber' and not match:
                    match = candidates.filtered(lambda item: normalized(item.code) == key)
                if kind == 'packaging' and not match:
                    code = source.split(maxsplit=1)[0]
                    match = candidates.filtered(lambda item: normalized(item.product_id.default_code) == normalized(code))
                chosen = previous[field] if previous and previous[field] in candidates else match
                commands.append(Command.create({'kind': kind, 'source': source,
                                                field: chosen.id if len(chosen) == 1 else False}))
        self.write({'reviewed': True, 'has_commercial': bool(commercial), 'accept_mixed_varieties': False,
                    'allow_mixed_raw_material': False, 'mapping_ids': commands, 'preview':
            _('%(orders)s OT, %(inputs)s tarjas de entrada, %(pallets)s pallets en %(outputs)s líneas, '
              '%(commercial)s tarjas comerciales y %(waste)s de desecho. Sobrepeso total: %(overweight).2f kg.',
              orders=len(groups), inputs=sum(len(g['fruta procesada']) for g in groups.values()),
              pallets=len({row['tag'] for row in outputs}), outputs=len(outputs), waste=len(waste),
              commercial=sum('tag' in row for row in commercial) +
                         sum(any('tag' not in row for row in group.get(_COMMERCIAL, [])) for group in groups.values()),
              overweight=overweight)})
        action = self.env.ref('step_packing_ticket_revision.action_external_packing_process_import').read()[0]
        action.update(res_id=self.id, views=[(action['view_id'][0], 'form')])
        return action

    def _check_input(self, tag, row, original=None):
        original = original if original is not None else tag
        receipt = tag.step_process_reception_id
        detail = tag.step_tag_line_ids
        quantities = tag.quant_ids.filtered(lambda quant: quant.quantity > 0)
        stock_matches = detail.product_id == quantities.product_id and all(
            not float_compare(
                sum(detail.filtered(lambda line: line.product_id == product).mapped('quantity')),
                sum(quantities.filtered(lambda quant: quant.product_id == product).mapped('quantity')),
                precision_rounding=product.uom_id.rounding,
            )
            for product in detail.product_id
        )
        if (not receipt or receipt.state != 'done' or receipt.fruit_guide_number != reference(row['guide'])
                or tag.step_tag_kind != 'C' or tag.step_tag_state != 'validated'
                or normalized(tag.especie_id.name) != normalized(row['species'])
                or normalized(tag.variedad_id.name) != normalized(row['variety'])
                or not quantities or not stock_matches
                or _SELECTIONS['fruit_type'].get(normalized(row['fruit_type'])) != tag.fruit_type
                or any(tag.quant_ids.mapped('reserved_quantity'))):
            raise UserError(_('Fila %(row)s. La tarja %(tag)s debe coincidir con la guía, variedad, cajas y kilos de una recepción validada, y tener stock sin reservas.',
                              row=row['number'], tag=row['tag']))
        boxes = tag.step_actual_boxes
        if row['boxes'] > boxes:
            raise UserError(_('Fila %(row)s. La tarja %(tag)s tiene solo %(boxes)s cajas disponibles.',
                              row=row['number'], tag=row['tag'], boxes=boxes))
        if row['boxes'] < boxes:
            if len(detail) != 1 or len(quantities) != 1 or not original.step_actual_boxes:
                raise UserError(_('El consumo parcial de %s requiere una tarja con un solo detalle y lote.', row['tag']))
            kilos = float_round(original.step_actual_kg * row['boxes'] / original.step_actual_boxes, precision_digits=2)
            if not 0 < kilos < tag.step_actual_kg:
                raise UserError(_('La aplicación de %s debe dejar un saldo positivo de cajas y kilos.', row['tag']))
            return kilos
        if original == tag and float_compare(tag.step_actual_kg, row['kilos'], precision_digits=2):
            raise UserError(_('Fila %(row)s. Los kilos de la tarja %(tag)s no coinciden con la recepción. '
                              'Excel: %(reported).2f kg; Odoo: %(calculated).2f kg.',
                              row=row['number'], tag=row['tag'], reported=row['kilos'], calculated=tag.step_actual_kg))
        return tag.step_actual_kg

    def _find_input(self, row):
        packages = self.env['stock.quant.package']
        guide = reference(row['guide'])
        domain = [('name', '=', row['tag']), ('company_id', '=', self.env.company.id),
                  ('step_process_reception_id.step_fruit_reversal_id', '=', False),
                  ('is_fruit_tag', '=', True), ('step_tag_kind', '=', 'C')]
        original = packages.search(
            [*domain, ('step_process_reception_id.fruit_guide_number', '=', guide)], limit=2
        )
        if len(original) != 1:
            if not original:
                received = packages.search(
                    [*domain, ('step_process_reception_id.state', '=', 'done')], limit=2
                )
                if len(received) == 1 and received.step_process_reception_id.fruit_guide_number:
                    raise UserError(_(
                        'Fila %(row)s. La tarja %(tag)s figura con la guía %(registered)s en Odoo '
                        'y la guía %(guide)s en el Excel. Revise Nº Guía.',
                        row=row['number'], tag=row['tag'], registered=received.step_process_reception_id.fruit_guide_number,
                        guide=guide,
                    ))
            raise UserError(_(
                'Fila %(row)s. La guía %(guide)s no identifica una tarja C única con folio %(tag)s '
                'en la empresa activa.',
                row=row['number'], guide=guide, tag=row['tag'],
            ))
        current = original
        current._lock_external_packages()
        while current.step_external_remainder_id:
            current = current.step_external_remainder_id
            current._lock_external_packages()
        if current.step_tag_state == 'repalletized':
            division = packages.search([
                ('company_id', '=', self.env.company.id), ('is_fruit_tag', '=', True),
                ('step_tag_kind', '=', 'C'), ('step_tag_state', '=', 'validated'),
                ('step_process_reception_id', '=', original.step_process_reception_id.id),
                ('step_tag_line_ids.source_package_id', '=', current.id),
                ('name', 'in', [f'{current.name}-1', f'{current.name}-2']),
            ])
            division._lock_external_packages()
            matches = division.filtered(lambda part: part.step_tag_state == 'validated'
                and len(part.step_tag_line_ids) == 1 and part.step_tag_line_ids.source_package_id == current
                and part.step_actual_boxes == row['boxes']
                and not float_compare(part.step_actual_kg, row['kilos'], precision_digits=2))
            if len(matches) == 1:
                current = matches
            elif division:
                raise UserError(_('Fila %(row)s. La tarja %(tag)s se dividió. Indique el folio de la parte vigente si las cajas y los kilos no identifican una única parte.',
                                  row=row['number'], tag=row['tag']))
        return original, current

    def _current_packages(self):
        company = self.env.company
        return [('step_tag_state', '!=', 'void'), '|', ('company_id', '=', company.id),
                ('step_packing_production_id.company_id', '=', company.id)]

    def _find_pallet(self, name):
        packages = self.env['stock.quant.package']
        domain = self._current_packages()
        if packages.sudo().search_count([('step_external_pallet_folio', 'in', [name, _pallet_base(name)]),
                                        *domain], limit=1):
            raise UserError(_('El folio %s ya identifica un pallet de varios calibres.', name))
        exact = packages.sudo().search([('name', '=', name), *domain])
        records = exact or packages.sudo().search([('name', '=', _pallet_base(name)), *domain])
        if not records:
            return packages
        targets = records.filtered(lambda tag: tag.is_fruit_tag and tag.step_tag_kind == 'E'
                                   and not tag.step_external_completion_of_id and not tag.step_external_completed_id)
        if len(targets) != 1:
            raise UserError(_('El folio %s ya existe o no identifica un único pallet vigente.', name))
        return targets.with_env(self.env)

    def _raise_process_balance(self, folio, line, checked_inputs, *, export, commercial, precaliber, waste, overweight):
        input_kg = sum(kilos for _row, _source, _original, kilos in checked_inputs)
        output_kg = export + commercial + precaliber + waste + overweight
        details = []
        for row, source, original, kilos in checked_inputs:
            detail = _('Fila %(row)s, tarja %(tag)s: %(boxes)s cajas, Excel %(reported).2f kg, '
                       'Odoo %(calculated).2f kg.',
                       row=row['number'], tag=row['tag'], boxes=row['boxes'],
                       reported=row['kilos'], calculated=kilos)
            if row['boxes'] < source.step_actual_boxes:
                detail += _(' Proporción de la recepción: %(kilos).2f kg / %(boxes)g cajas.',
                            kilos=original.step_actual_kg, boxes=original.step_actual_boxes)
            details.append(detail)
        raise UserError(_(
            'La salida supera los kilos ingresados al proceso. OP %(folio)s, línea %(line)s.\n'
            'Entrada calculada: %(input).2f kg. Salida total: %(output).2f kg. '
            'Merma: %(loss).2f kg.\n'
            'Exportación: %(export).2f kg; comercial: %(commercial).2f kg; '
            'precalibre: %(precaliber).2f kg; desecho: %(waste).2f kg; sobrepeso: %(overweight).2f kg.\n'
            'Las tarjas preexistentes aportan únicamente los kilos agregados en esta OP.\n'
            'Detalle de kilos de entrada:\n%(details)s',
            folio=folio, line=line, input=input_kg, output=output_kg, loss=input_kg - output_kg,
            export=export, commercial=commercial, precaliber=precaliber, waste=waste,
            overweight=overweight, details='\n'.join(details),
        ))

    def _create_process(self, folio, line, group, mappings, overweight):
        raw, outputs = group['fruta procesada'], group['fruta embalada']
        commercial = group.get(_COMMERCIAL, [])
        packages = self.env['stock.quant.package']
        company = self.env.company
        inputs = packages
        input_rows = {}
        checked_inputs = []
        applications = []
        input_kg = 0
        for row in raw:
            original, tag = self._find_input(row)
            kilos = self._check_input(tag, row, original)
            input_kg += kilos
            checked_inputs.append((row, tag, original, kilos))
            if row['boxes'] < tag.step_actual_boxes or original != tag:
                applications.append(Command.create({'original_id': original.id, 'source_id': tag.id,
                    'boxes': row['boxes'], 'kilos': kilos, 'reported_kg': row['kilos'],
                    'consumed_id': tag.id if row['boxes'] == tag.step_actual_boxes else False}))
            if tag in input_rows:
                raise UserError(_('Fila %(row)s. La tarja %(tag)s ya se aplicó en la fila %(first)s.',
                                  row=row['number'], tag=tag.name, first=input_rows[tag]['number']))
            input_rows[tag] = row
            inputs |= tag
        dates = {row['date'] for row in outputs}
        identities = {tuple(normalized(row[key]) for key in ('producer', 'species', 'variety', 'fruit_type'))
                      for row in raw + outputs}
        if len(dates) != 1 or len(identities) != 1 or len(inputs.fundo_id) != 1 or len(inputs.step_producer_id) != 1:
            raise UserError(_('La OP externa %s debe tener una fecha, un productor, un fundo y una variedad.', folio))
        identity = next(iter(identities))[:3]
        for row in commercial:
            if tuple(normalized(row[key]) for key in ('producer', 'species', 'variety')) != identity:
                raise UserError(_('Fila %s. La fruta comercial debe coincidir con el productor, especie y variedad de la OP.', row['number']))
        if sum(row['kilos'] for row in outputs + commercial) > input_kg + 0.005:
            result_kilos = defaultdict(float)
            for row in commercial:
                result_kilos[row.get('result', 'commercial')] += row['kilos']
            self._raise_process_balance(
                folio, line, checked_inputs, export=sum(row['kilos'] for row in outputs),
                commercial=result_kilos['commercial'], precaliber=result_kilos['precaliber'],
                waste=result_kilos['waste'], overweight=overweight,
            )
        assigned = self.env['step.packing.production'].sudo().search([
            ('company_id', '=', company.id), ('step_packing_input_tag_ids', 'in', inputs.ids),
        ]).step_packing_input_tag_ids
        assigned_ids = set(assigned.ids)
        if assigned_ids:
            conflicts = []
            for tag, row in input_rows.items():
                if tag.id in assigned_ids:
                    label = row['tag']
                    if label != tag.name:
                        label = _('%(folio)s (tarja disponible %(name)s)', folio=label, name=tag.name)
                    conflicts.append(_('Fila %(row)s, tarja %(tag)s', row=row['number'], tag=label))
            raise UserError(_('Tarjas de la OP %(folio)s ya asignadas a otra OT:\n%(conflicts)s',
                              folio=folio, conflicts='\n'.join(conflicts)))

        first = inputs[0]
        products = inputs.step_tag_line_ids.product_id
        mixed_products = len(products) > 1
        mixed_packaging = len(inputs.step_packaging_id) > 1
        if not self.allow_mixed_raw_material:
            if mixed_products:
                raise UserError(_('La OP %s debe tener un solo producto de materia prima.', folio))
            if mixed_packaging:
                raise UserError(_('La OP %s debe tener un solo embalaje de materia prima.', folio))
        ot = self.env['step.packing.production'].with_context(_external_multitag=IMPORT).create({
            'company_id': company.id, 'packing_partner_id': self.packing_id.id, 'date': next(iter(dates)),
            'process_type_id': self.process_type_id.id, 'step_packing_line_id': self.line_id.id,
            'step_packing_order_id': self.order_id.id,
            'raw_product_id': products.id if len(products) == 1 else False,
            'step_mixed_raw_material': mixed_products or mixed_packaging,
            'fruit_fundo_id': first.fundo_id.id, 'fruit_grower_id': first.step_producer_id.id,
            'fruit_species_id': first.especie_id.id, 'fruit_variety_id': first.variedad_id.id,
            'step_external_process_folio': folio, 'step_external_process_line': line,
            'step_packing_input_tag_ids': [Command.set(inputs.ids)],
            'step_external_input_ids': applications,
            'step_packing_overweight_kg': overweight,
        })
        kg = self.env.ref('uom.product_uom_kgm')
        tag_values = {
            'is_fruit_tag': True, 'step_packing_production_id': ot.id, 'step_packing_line_id': self.line_id.id,
            'step_producer_id': first.step_producer_id.id, 'fundo_id': first.fundo_id.id,
            'especie_id': first.especie_id.id, 'variedad_id': first.variedad_id.id, 'fruit_type': first.fruit_type,
        }
        pallet_issues = []
        for row in outputs:
            packaging = mappings['packaging', normalized(row['packaging'])].packaging_id
            caliber = mappings['caliber', normalized(row['caliber'])].caliber_id
            product = packaging.product_id
            if not product.is_storable or product.tracking == 'serial':
                raise UserError(_('Seleccione un embalaje con producto almacenable y sin seguimiento por serie.'))
            quantity = (kg._compute_quantity(row['kilos'], product.uom_id, round=False)
                        if product.uom_id.category_id == kg.category_id else row['boxes'])
            accepted_varieties = self.env['step.variedad']
            try:
                target = packages if row['output_name'] != row['tag'] else self._find_pallet(row['tag'])
                pallet_type = target.package_type_id if target.package_type_id.step_export_boxes_per_pallet else self.pallet_type_id
                if target:
                    accepted_varieties = ot._check_external_completion(target, pallet_type, row['boxes'],
                        first.especie_id, first.variedad_id, first.fruit_type, packaging,
                        accept_mixed_varieties=self.accept_mixed_varieties)
            except UserError as error:
                pallet_issues.append(_('Fila %(row)s, folio %(folio)s. %(issue)s',
                    row=row['number'], folio=row['tag'], issue=str(error)))
                continue
            name = f'{row["tag"]}-OT{ot.id}' if target and row['tag'] == target.name else row['output_name']
            packages.with_context(_external_multitag=IMPORT).create({
                **tag_values, 'name': name, 'step_tag_kind': 'E', 'step_packing_result': 'export',
                'package_type_id': pallet_type.id, 'step_external_completion_of_id': target.id,
                'step_external_accepted_variety_ids': [Command.set(accepted_varieties.ids)],
                'step_packaging_id': packaging.id, 'fruit_caliber_id': caliber.id, 'box_count': row['boxes'],
                'step_external_pallet_reference': reference(row['reference']),
                'step_external_pallet_export_kg': row['export_kilos'],
                'step_external_pallet_folio': row['tag'] if row['output_name'] != row['tag'] else False,
                'step_tag_line_ids': [Command.create({'producer_id': first.step_producer_id.id,
                    'product_id': product.id, 'quantity': quantity, 'boxes': row['boxes'], 'kilos': row['kilos']})],
            })
        if pallet_issues:
            raise UserError(_('Revise los pallets de la OP %(folio)s, línea %(line)s.\n%(issues)s',
                              folio=folio, line=line, issues='\n'.join(pallet_issues)))
        detailed = [row for row in commercial if 'tag' in row]
        summary = [row for row in commercial if 'tag' not in row]
        if summary:
            detailed.append({'tag': folio, 'result': 'commercial',
                             'boxes': sum(row['boxes'] for row in summary),
                             'kilos': sum(row['kilos'] for row in summary)})
        for row in detailed:
            mapping = mappings.get(('packaging', normalized(row.get('packaging'))))
            boxes, kilos = row['boxes'], row['kilos']
            if row['result'] == 'waste':
                self.env['step.external.packing.waste'].with_context(_external_multitag=IMPORT).create({
                    'production_id': ot.id, 'name': row['tag'], 'packaging_id': mapping.packaging_id.id,
                    'boxes': boxes, 'gross_kg': row['gross_kilos'], 'net_kg': kilos,
                })
                continue
            product = self.commercial_product_id
            packages.create({
                **tag_values, 'name': row['tag'], 'step_tag_kind': 'N', 'step_packing_result': row['result'],
                'box_count': boxes, 'step_packaging_id': mapping.packaging_id.id if mapping else False,
                'step_external_pallet_gross_kg': row.get('gross_kilos', 0),
                'step_tag_line_ids': [Command.create({'producer_id': first.step_producer_id.id,
                    'product_id': product.id, 'quantity': kg._compute_quantity(kilos, product.uom_id, round=False),
                    'boxes': boxes, 'kilos': kilos})],
            })
        ot._packing_stock_location(inputs)
        ot._check_external_completion_tags()
        if float_compare(ot.step_packing_loss_kg, 0, precision_digits=2) < 0:
            self._raise_process_balance(
                folio, line, checked_inputs, export=ot.step_packing_export_kg,
                commercial=ot.step_packing_commercial_kg, precaliber=ot.step_packing_precaliber_kg,
                waste=ot.step_packing_waste_kg, overweight=ot.step_packing_overweight_kg,
            )
        ot._check_packing_tags()
        return ot

    def _check_process_folios(self, groups, mappings):
        source_names = set()
        by_pallet = {}
        result_names = set()
        masters = self.env['step.external.fruit.reception.import']
        packaging = masters._masters('product.packaging')
        calibers = masters._masters('step.management.fruit.caliber')
        waste_names = set()
        for key, group in groups.items():
            for row in group['fruta procesada']:
                if row['tag'] in source_names:
                    raise UserError(_('Fila %(row)s. La tarja de entrada %(tag)s se repite.', row=row['number'], tag=row['tag']))
                source_names.add(row['tag'])
            for row in group['fruta embalada'] + group.get(_COMMERCIAL, []):
                if row.get('result') == 'commercial':
                    product = self.commercial_product_id
                    if (not product.active or not product.is_storable or product.tracking == 'serial'
                            or product.uom_id.category_id != self.env.ref('uom.product_uom_kgm').category_id):
                        raise UserError(_('Fila %s. Seleccione un producto almacenable por peso y sin seguimiento por serie para esta salida.', row['number']))
                    if 'tag' not in row:
                        result_names.add(key[0])
                        continue
                if 'result' in row:
                    if row['tag'] in result_names or row['tag'] in waste_names:
                        raise UserError(_('Fila %(row)s. El folio de fruta IQF / Merma %(tag)s se repite.', row=row['number'], tag=row['tag']))
                    names = waste_names if row['result'] == 'waste' else result_names
                    names.add(row['tag'])
                selected_packaging = mappings.get(('packaging', normalized(row['packaging'])))
                if not selected_packaging or selected_packaging.packaging_id not in packaging:
                    raise UserError(_('Fila %s. Revise la equivalencia de embalaje.', row['number']))
                if 'result' in row:
                    continue
                selected_caliber = mappings.get(('caliber', normalized(row['caliber'])))
                if not selected_caliber or selected_caliber.caliber_id not in calibers:
                    raise UserError(_('Fila %s. Revise la equivalencia de calibre.', row['number']))
                order_key, rows_by_caliber = by_pallet.setdefault(row['tag'], (key, {}))
                caliber = selected_caliber.caliber_id
                if key != order_key or caliber in rows_by_caliber:
                    raise UserError(_('Fila %(row)s. El pallet %(tag)s solo puede repetirse en la misma OP y línea con calibres distintos.',
                                      row=row['number'], tag=row['tag']))
                rows_by_caliber[caliber] = row
        output_names = result_names | waste_names
        if source_names & (by_pallet.keys() | output_names) or by_pallet.keys() & output_names:
            raise UserError(_('Un folio coincide entre las tarjas de entrada, pallets y tarjas de fruta IQF / Merma.'))
        mixed = {name for name, (_key, rows) in by_pallet.items() if len(rows) > 1}
        new_names = set()
        for name, (_key, rows) in by_pallet.items():
            for index, row in enumerate(rows.values(), 1):
                row['output_name'] = f'{name}-C{index}' if name in mixed else name
                if name in mixed:
                    new_names.add(row['output_name'])
        if new_names & (source_names | by_pallet.keys() | output_names):
            raise UserError(_('Un folio generado para un calibre coincide con otro folio del Excel.'))
        return source_names, set(by_pallet), result_names, mixed, new_names

    def _check_existing_output_folios(self, groups, result_names, mixed, new_names):
        reserved = result_names | mixed | new_names | {_pallet_base(name) for name in mixed}
        if not reserved:
            return
        packages = self.env['stock.quant.package'].sudo().search([
            '|', ('name', 'in', sorted(reserved)), ('step_external_pallet_folio', 'in', sorted(reserved)),
            *self._current_packages(),
        ])
        if not packages:
            return
        existing = defaultdict(set)
        for package in packages:
            label = (_('tarja %(kind)s %(name)s', kind=package.step_tag_kind, name=package.name)
                     if package.is_fruit_tag and package.step_tag_kind else _('paquete %s', package.name))
            for name in reserved & {package.name, package.step_external_pallet_folio}:
                existing[name].add(label)

        issues = []
        for (folio, line), group in groups.items():
            for row in group['fruta embalada']:
                tag = row['tag']
                if tag not in mixed:
                    continue
                matches = existing[tag] | existing[_pallet_base(tag)] | existing[row['output_name']]
                if matches:
                    issues.append(_('Fila %(row)s, OP %(op)s, línea %(line)s, Fruta embalada. '
                                    'Pallet %(tag)s (folio de salida %(output)s). En Odoo: %(matches)s.',
                                    row=row['number'], op=folio, line=line, tag=tag, output=row['output_name'],
                                    matches=', '.join(sorted(matches))))
            for row in group.get(_COMMERCIAL, []):
                if row['result'] != 'commercial':
                    continue
                tag = row.get('tag', folio)
                if existing[tag]:
                    output = tag if 'tag' in row else _('%s (generado desde el número de OP)', tag)
                    issues.append(_('Fila %(row)s, OP %(op)s, línea %(line)s, Fruta IQF / Merma. '
                                    'Folio de salida %(output)s. En Odoo: %(matches)s.',
                                    row=row['number'], op=folio, line=line, output=output,
                                    matches=', '.join(sorted(existing[tag]))))
        raise UserError(_('Hay folios de salida que ya se usan en Odoo. Revise los folios y las tarjas indicadas '
                          'antes de volver a importar.\n%(issues)s', issues='\n'.join(issues)))

    def action_import(self):
        self.ensure_one()
        company = self.env.company
        if (company != self.company_id or self.line_id.company_id != company
                or not self.packing_id.step_export_packing or self.process_type_id.step_category != 'packing'
                or self.order_id and (self.order_id.company_id != company or self.order_id.state != 'validated')):
            raise UserError(_('Seleccione una planta y una línea de la empresa activa y un tipo de proceso de embalaje.'))
        groups, overweight = self._read_process()
        if self.order_id and len({folio for folio, _ in groups}) != 1:
            raise UserError(_('Seleccione una OP de Odoo solo al importar una única OP externa.'))
        mappings = {(line.kind, normalized(line.source)): line for line in self.mapping_ids}
        source_names, out_names, result_names, mixed, new_names = self._check_process_folios(groups, mappings)
        for name in sorted(source_names | out_names | result_names | new_names | {_pallet_base(name) for name in out_names}):
            self.env.cr.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,0))', ['steps-process-tag:' + name])
        self._check_existing_output_folios(groups, result_names, mixed, new_names)
        with self.env.cr.savepoint():
            orders = self.env['step.packing.production']
            for (folio, line), group in groups.items():
                orders |= self._create_process(folio, line, group, mappings, overweight)
            if self.template_id:
                self.template_id._remember_aliases([
                    {'source': row.source, 'source_key': normalized(row.source), 'kind': 'process_' + row.kind,
                     'packaging_id': row.packaging_id.id, 'caliber_id': row.caliber_id.id}
                    for row in mappings.values() if row.packaging_id or row.caliber_id
                ])
        return {'type': 'ir.actions.act_window', 'name': _('Órdenes de trabajo importadas'),
                'res_model': orders._name, 'views': [(False, 'list'), (False, 'form')],
                'domain': [('id', 'in', orders.ids)]}


class ExternalPackingProcessMapping(models.TransientModel):
    _name = 'step.external.packing.process.mapping'
    _description = 'Equivalencia del Excel de Packing'
    _order = 'kind, source'

    wizard_id = fields.Many2one('step.external.packing.process.import', required=True, ondelete='cascade')
    kind = fields.Selection([('packaging', 'Embalaje'), ('caliber', 'Calibre')], required=True)
    source = fields.Char(required=True)
    packaging_id = fields.Many2one('product.packaging', string='Embalaje')
    caliber_id = fields.Many2one('step.management.fruit.caliber', string='Calibre')
