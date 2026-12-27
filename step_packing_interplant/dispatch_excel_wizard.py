"""Import shipment guides and lists through the native dispatch transaction."""
import base64
import binascii
from zipfile import BadZipFile

from odoo import _, Command, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.tools.float_utils import float_compare
from openpyxl.utils.exceptions import InvalidFileException

from odoo.addons.step_export_branch_consolidation.models import branch_companies
from .dispatch_excel import HEADERS, normalized, read_groups, text, positive, read_date


class DispatchExcel(models.TransientModel):
    _name = 'step.packing.dispatch.excel'
    _description = 'Carga de embarques y despachos por Excel'

    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company)
    matrix_id = fields.Many2one(related='company_id.root_id')
    file = fields.Binary(string='Planilla Excel', required=True, attachment=False)
    filename = fields.Char()
    sales_program_id = fields.Many2one('step.export.sales.program', string='Programa vigente para embarque nuevo')
    receiver_id = fields.Many2one('res.partner', string='Recibidor', domain=[('step_export', '=', True)])
    origin_port_id = fields.Many2one('l10n_cl.customs_port', string='Puerto de embarque')
    destination_port_id = fields.Many2one('l10n_cl.customs_port', string='Puerto de destino')
    country_id = fields.Many2one('res.country', string='País de destino')
    transport_type = fields.Selection([('sea', 'Marítimo'), ('air', 'Aéreo'), ('land', 'Terrestre')], string='Tipo de embarque')
    packing_date = fields.Date(string='Fecha de Packing List')
    dispatch_type_id = fields.Many2one('step.freight.dispatch.type', string='Tipo de despacho', domain=[('step_recipient_kind', '=', 'shipment')])
    reason_id = fields.Many2one('step.dispatch.transfer.reason', string='Razón del traslado')
    driver_id = fields.Many2one('res.partner', string='Chofer', domain=[('step_chofer', '=', True)])
    carrier_id = fields.Many2one('res.partner', string='Transportista', domain=[('step_carga', '=', True)])
    route_id = fields.Many2one('step.freight.route', string='Tramo')
    origin_address = fields.Char(string='Dirección de origen')
    destination_address = fields.Char(string='Dirección de destino', required=True)
    truck_plate = fields.Char(string='Patente camión')
    freight_paid = fields.Boolean(string='Paga flete')
    preview = fields.Text(readonly=True)

    def _groups(self):
        self.ensure_one()
        if self.company_id != self.env.company:
            raise AccessError(_('Active la empresa de carga antes de importar.'))
        if self.company_id.root_id not in self.env.user.company_ids:
            raise AccessError(_('Necesita acceso a la empresa matriz del embarque.'))
        if not self.file or not (self.filename or '').lower().endswith('.xlsx'):
            raise UserError(_('Seleccione una planilla .xlsx.'))
        try:
            return read_groups(base64.b64decode(self.file, validate=True))
        except (ValueError, binascii.Error, BadZipFile, InvalidFileException) as error:
            raise UserError(_('No se pudo leer el Excel: %s', str(error))) from None

    def _lookup(self, model, value, label, domain=(), fallback=False, fields_to_match=('name',), required=True):
        records = self.env[model].search(list(domain))
        if value:
            matches = records.filtered(lambda record: self._record_matches(record, value, fields_to_match))
            if len(matches) == 1:
                return matches
            if len(matches) > 1 and fallback in matches:
                return fallback
            if not matches and fallback and fallback in records:
                return fallback
            raise UserError(_('%(label)s «%(value)s» no tiene una coincidencia única; seleccione el maestro en el formulario.',
                              label=label, value=value))
        if fallback and fallback in records:
            return fallback
        if required:
            raise UserError(_('Complete %s en el Excel o en el formulario.', label))
        return records.browse()

    @staticmethod
    def _record_matches(record, value, fields_to_match):
        key = normalized(value).replace('[', '').replace(']', '')
        return bool(record) and any(normalized(record[name]).replace('[', '').replace(']', '') == key
                                    for name in fields_to_match if name in record._fields)

    def _tags(self, group):
        tags = self.env['stock.quant.package']
        for row, values in group['rows']:
            tag = tags.search([('name', '=', values[26]), ('company_id', '=', self.company_id.id),
                               ('is_fruit_tag', '=', True), ('step_tag_kind', '=', 'E')])
            if len(tag) != 1:
                raise UserError(_('Fila %(row)s: tarja E %(folio)s inexistente o ambigua en la empresa de carga.',
                                  row=row, folio=values[26]))
            checks = [(11, tag.step_tag_line_ids.producer_id, ('name', 'ref', 'display_name')),
                      (12, tag.especie_id, ('name', 'display_name')),
                      (13, tag.variedad_id, ('name', 'display_name')),
                      (14, tag.step_tag_line_ids.product_id, ('name', 'default_code', 'display_name')),
                      (15, tag.step_packaging_id, ('name', 'barcode', 'display_name'))]
            for column, records, keys in checks:
                if values.get(column) and (not records or any(not self._record_matches(r, values[column], keys) for r in records)):
                    raise UserError(_('Fila %(row)s: %(field)s no coincide con la tarja %(folio)s.',
                                      row=row, field=HEADERS[column], folio=tag.name))
            if (float_compare(sum(tag.step_tag_line_ids.mapped('boxes')), values[27], precision_digits=3)
                    or float_compare(tag.step_actual_kg, values[28], precision_digits=3)):
                raise UserError(_('Fila %(row)s: las cajas o kilos reales difieren del detalle vigente de %(folio)s.',
                                  row=row, folio=tag.name))
            if values.get(10) and tag.step_packing_production_id:
                try:
                    process_date = read_date(values[10], row, HEADERS[10])
                except ValueError as error:
                    raise UserError(str(error)) from None
                if process_date != tag.step_packing_production_id.date:
                    raise UserError(_('Fila %s: fecha de packing distinta de la OT de origen.', row))
            tags |= tag
        return tags

    def _resolve(self, key, group):
        header = group['header']
        company = self.company_id
        if header.get(9) and not self._record_matches(company, header[9], ('name', 'display_name')):
            raise UserError(_('La planta «%s» no corresponde a la empresa activa.', header[9]))
        tags = self._tags(group)
        receiver = self._lookup('res.partner', header.get(5), 'Recibidor', [('step_export', '=', True)], self.receiver_id, ('name', 'ref', 'display_name'))
        country = self._lookup('res.country', header.get(7), 'País destino', fallback=self.country_id, fields_to_match=('name', 'code'))
        origin = self._lookup('l10n_cl.customs_port', header.get(6), 'Puerto embarque', fallback=self.origin_port_id, fields_to_match=('name', 'code', 'display_name'))
        destination = self._lookup('l10n_cl.customs_port', header.get(8), 'Puerto destino', [('country_id', '=', country.id)], self.destination_port_id, ('name', 'code', 'display_name'))
        transport = {'maritimo': 'sea', 'aereo': 'air', 'terrestre': 'land'}.get(normalized(header.get(4))) or self.transport_type
        if not transport:
            raise UserError(_('Complete el tipo de embarque de %s.', key[1]))
        dispatch_kind = self._lookup('step.freight.dispatch.type', header.get(19), 'Tipo despacho',
            [('step_recipient_kind', '=', 'shipment'), '|', ('company_ids', '=', False), ('company_ids', 'in', company.ids)], self.dispatch_type_id)
        reason = self._lookup('step.dispatch.transfer.reason', text(header.get(20)).split('.')[0], 'Razón traslado', fallback=self.reason_id, fields_to_match=('name', 'code', 'display_name'))
        driver = self._lookup('res.partner', header.get(23), 'Chofer', [('step_chofer', '=', True)], self.driver_id, ('name', 'ref', 'display_name'))
        carrier = self._lookup('res.partner', header.get(24), 'Transportista', [('step_carga', '=', True)], self.carrier_id, ('name', 'ref', 'display_name'))
        route = self._lookup('step.freight.route', header.get(25), 'Tramo', [('company_id', '=', company.id)], self.route_id, required=False)
        date = header.get(1) or self.packing_date
        address = header.get(21) or self.origin_address
        plate = header.get(22) or self.truck_plate
        if not date or not address or not plate:
            raise UserError(_('Complete fecha del Packing List, dirección de origen y patente para la guía %s.', key[2]))
        return {'key': key, 'tags': tags, 'rows': group['rows'], 'receiver': receiver, 'country': country,
                'origin': origin, 'destination': destination, 'transport': transport, 'date': date,
                'guide_values': {'company_id': company.id, 'external_folio': key[2], 'date': date,
                    'dispatch_type_id': dispatch_kind.id, 'transfer_reason_id': reason.id,
                    'partner_id': receiver.id, 'carrier_id': carrier.id, 'driver_partner_id': driver.id,
                    'origin_address': address, 'destination_address': self.destination_address,
                    'truck_plate': plate, 'freight_route_id': route.id, 'freight_paid': self.freight_paid or dispatch_kind.paga_flete == 'si',
                    'load_tag_ids': [Command.set(tags.ids)]}}

    def _prepare(self):
        groups = self._groups()
        scoped = self.with_context(allowed_company_ids=branch_companies(self.env, self.company_id).ids)
        prepared = [scoped._resolve(key, group) for key, group in groups.items()]
        guides = set()
        lists = set()
        for key in groups:
            if key[0] in lists or key[2] in guides:
                raise UserError(_('Cada guía debe corresponder a un único Packing List en la carga.'))
            lists.add(key[0])
            guides.add(key[2])
        return scoped, prepared

    def action_preview(self):
        _scoped, documents = self._prepare()
        self.preview = '\n'.join(_('%(name)s · embarque %(shipment)s · guía %(guide)s · %(tags)s tarjas',
            name=d['key'][0], shipment=d['key'][1], guide=d['key'][2], tags=len(d['tags'])) for d in documents)
        return {'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': self.id,
                'view_mode': 'form', 'target': 'new'}

    def _shipment(self, number, documents):
        matrix = self.company_id.root_id
        shipment_model = self.env['step.export.export'].with_company(matrix)
        self.env.cr.execute('SELECT pg_advisory_xact_lock(hashtext(%s))', [f'dispatch-excel:{matrix.id}:{number}'])
        shipment = shipment_model.search([('company_id', '=', matrix.id), ('shipment_number', '=', number)])
        first = documents[0]
        all_tags = self.env['stock.quant.package']
        for document in documents:
            all_tags |= document['tags']
        species = all_tags.especie_id
        season = all_tags.step_export_season_id
        if len(species) != 1 or len(season) != 1 or any(not t.especie_id or not t.step_export_season_id for t in all_tags):
            raise UserError(_('El embarque %s debe tener una sola especie y temporada en las tarjas.', number))
        values = {'receiver_id': first['receiver'].id, 'destination_country_id': first['country'].id,
                  'origin_port_id': first['origin'].id, 'destination_port_id': first['destination'].id,
                  'transport_type': first['transport'], 'species_id': species.id, 'season_id': season.id}
        if any(any(d[field] != first[field] for field in ('receiver', 'country', 'origin', 'destination', 'transport')) for d in documents):
            raise UserError(_('Los datos de embarque %s no coinciden entre guías.', number))
        if shipment:
            expected = {'state': 'validated', **values}
            labels = {
                'state': _('Estado del embarque'), 'receiver_id': _('Recibidor'),
                'destination_country_id': _('País de destino'), 'origin_port_id': _('Puerto de embarque'),
                'destination_port_id': _('Puerto de destino'), 'transport_type': _('Tipo de embarque'),
                'species_id': _('Especie'), 'season_id': _('Temporada'),
            }
            differences = []
            for field, value in expected.items():
                current = shipment[field]
                definition = shipment._fields[field]
                if definition.type == 'many2one':
                    target = self.env[definition.comodel_name].browse(value)
                    if current == target:
                        continue
                    current_label = current.display_name or _('Sin informar')
                    expected_label = target.display_name or _('Sin informar')
                else:
                    if current == value:
                        continue
                    selection = dict(definition._description_selection(shipment.env))
                    current_label = selection.get(current) or _('Sin informar')
                    expected_label = selection[value]
                differences.append(_('%(field)s — Embarque: %(current)s | Carga: %(expected)s',
                    field=labels[field], current=current_label, expected=expected_label))
            if differences:
                raise UserError(_('El embarque %(number)s existente debe estar validado y coincidir con '
                    'los datos de la carga. Revise las siguientes diferencias:\n%(differences)s',
                    number=number, differences='\n'.join(differences)))
            return shipment
        domain = [('company_id', '=', matrix.id), ('state', '=', 'current'), ('partner_id', '=', first['receiver'].id),
                  ('season_id', '=', season.id), ('species_id', '=', species.id)]
        programs = shipment_model.env['step.export.sales.program'].search(domain)
        program = self.sales_program_id if self.sales_program_id else programs
        if len(program) != 1 or program not in programs:
            raise UserError(_('Seleccione un programa de ventas vigente para el nuevo embarque %s.', number))
        lines = []
        for document in documents:
            for row, attributes in document['rows']:
                tag = document['tags'].filtered(lambda t: t.name == attributes[26])
                products = tag.step_tag_line_ids.product_id
                if len(products) != 1 or not tag.step_packaging_id:
                    raise UserError(_('Fila %s: el nuevo embarque requiere un producto y embalaje únicos por tarja.', row))
                try:
                    boxes = positive(attributes.get(17) or attributes[27], 'Cajas por pallet', row)
                    rate = positive(attributes.get(18) or attributes[28] / attributes[27], 'Kg por caja', row)
                except ValueError as error:
                    raise UserError(str(error)) from None
                lines.append(Command.create({'product_id': products.id, 'packaging_id': tag.step_packaging_id.id,
                    'variety_id': tag.variedad_id.id, 'pallet_qty': 1, 'boxes_per_pallet': boxes, 'kg_per_box': rate}))
        shipment = shipment_model.create(dict(values, company_id=matrix.id, name=number, shipment_number=number,
            date=first['date'], sales_program_id=program.id, line_ids=lines))
        shipment.action_validate_shipment()
        return shipment

    def action_import(self):
        self.ensure_one()
        scoped, documents = self._prepare()
        if not self.preview:
            raise UserError(_('Revise primero la carga.'))
        with self.env.cr.savepoint():
            packing_model = scoped.env['step.export.packing.list']
            guide_model = scoped.env['step.dispatch.guide']
            shipments = {}
            packings = packing_model.browse()
            for number in sorted({d['key'][1] for d in documents}):
                items = [d for d in documents if d['key'][1] == number]
                shipments[number] = scoped._shipment(number, items)
            for doc in documents:
                packing_number, shipment_number, guide_number = doc['key']
                shipment = shipments[shipment_number]
                guide = guide_model.search([('company_id', '=', self.company_id.id), ('external_folio', '=', guide_number)])
                existing = packing_model.search([('guide_id', '=', guide.id)]) if guide else packing_model.browse()
                if guide:
                    if (guide.state == 'confirmed' and guide.step_export_shipment_id == shipment
                            and guide.load_tag_ids == doc['tags'] and existing.name == packing_number and existing.date == doc['date']):
                        packings |= existing
                        continue
                    raise UserError(_('La guía %s ya existe y debe revisarse antes de importar.', guide_number))
                if packing_model.search_count([('company_id', '=', shipment.company_id.id), ('name', '=', packing_number)]):
                    raise UserError(_('El Packing List %s ya está registrado.', packing_number))
                guide = guide_model.create(dict(doc['guide_values'], step_export_shipment_id=shipment.id))
                guide.action_load_pallet_detail()
                guide.action_confirm()
                packing = packing_model.create({'name': packing_number, 'shipment_id': shipment.id,
                    'guide_id': guide.id, 'date': doc['date']})
                packings |= packing
        return {'type': 'ir.actions.act_window', 'name': _('Packing Lists importados'), 'res_model': packings._name,
                'view_mode': 'list,form', 'domain': [('id', 'in', packings.ids)], 'target': 'current',
                'context': {'allowed_company_ids': scoped.env.companies.ids}}
