from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError


class PackingDashboard(models.Model):
    _inherit = 'step.packing.order'

    def _dashboard_day(self, value):
        return fields.Datetime.context_timestamp(self, value).date() if value else False

    def _dashboard_production_row(self, production):
        input_kg = production.step_packing_input_kg
        export_kg = production.step_packing_export_kg
        loss_kg = production.step_packing_loss_kg
        return {
            'id': production.id, 'name': production.name, 'state': production.state,
            'state_label': dict(production._fields['state'].selection).get(production.state),
            'order': production.step_packing_order_id.name or '',
            'product': production.product_id.display_name or '',
            'species': production.fruit_species_id.display_name or '',
            'variety': production.fruit_variety_id.display_name or '',
            'input_kg': input_kg, 'export_kg': export_kg, 'loss_kg': loss_kg,
            'commercial_kg': production.step_packing_commercial_kg,
            'precaliber_kg': production.step_packing_precaliber_kg,
            'waste_kg': production.step_packing_waste_kg,
            'export_percent': export_kg / input_kg * 100 if input_kg > 0 else None,
            'loss_percent': loss_kg / input_kg * 100 if input_kg > 0 else None,
        }

    @api.model
    def get_dashboard_data(self, period='season', date_from=None, date_to=None, species_id=None):
        """Read native records in the active company; never manufacture stock totals.

        Flows use their business event date. Stock is the current validated stock
        of tags originating in the selected period (not a reconstructed ledger).
        Repacking creates new identifiers, not a second receipt or production.
        """
        if period not in ('day', 'week', 'month', 'season', 'custom'):
            raise ValidationError(_('Seleccione un período válido.'))
        try:
            species_id = int(species_id or 0)
            start, end = fields.Date.to_date(date_from), fields.Date.to_date(date_to)
        except (ValueError, TypeError):
            raise ValidationError(_('Seleccione fechas y especie válidas.'))
        if period == 'custom' and (not start or not end or start > end):
            raise ValidationError(_('Indique Desde y Hasta; Desde no puede ser posterior a Hasta.'))
        company = self.env.company
        company_domain = [('company_id', '=', company.id)]
        productions = self.env['step.packing.production'].search(company_domain, order='id desc')
        orders = self.search(company_domain, order='id desc')
        repack_lines = self.env['step.packing.repack.line'].search([
            ('repack_id.company_id', '=', company.id), ('repack_id.state', '=', 'done')])
        receipt_lines = self.env['step.packing.picking.tag.line'].search(company_domain + [
            ('picking_id.state', '=', 'done'), ('picking_id.picking_type_id.code', '=', 'incoming')])
        # Historical empty packages can lose native company_id when their last
        # quant is consumed. Attribute only packages proven by this company's
        # actual documents; never include all unassigned packages or use sudo.
        completed_productions = productions.filtered(lambda p: p.state in ('closed', 'costed', 'accounted'))
        traced_tags = (completed_productions.step_packing_input_tag_ids | completed_productions.step_packing_output_tag_ids
                       | repack_lines.source_package_id | repack_lines.target_package_id | receipt_lines.package_id)
        production_days = {
            tag.id: production.date for production in completed_productions
            for tag in production.step_packing_output_tag_ids
        }
        packed_receipt_days = {}
        for line in receipt_lines.filtered(lambda row: row.picking_id.step_fruit_reception_kind == 'packed'):
            day = self._dashboard_day(line.picking_id.date_done)
            if day:
                tag_id = line.package_id.id
                packed_receipt_days[tag_id] = min(day, packed_receipt_days.get(tag_id, day))
        # Conversions are independent arrivals in the raw-fruit cohort.
        # Only the E source of a completed, explicitly linked conversion is
        # removed from the packed receipt totals. Ordinary repacking retains
        # the historical E reception even after its stock has been consumed.
        converted_exports = set()
        if 'step_packed_conversion_of_id' in self.env['stock.picking']._fields:
            conversions = receipt_lines.filtered(
                lambda line: line.picking_id.step_packed_conversion_of_id
                and line.picking_id.step_fruit_reception_kind == 'process'
                and line.package_id.step_tag_kind == 'C')
            for line in conversions:
                origin = line.picking_id.step_packed_conversion_of_id
                if origin.company_id == company and origin.state == 'done' and origin.step_fruit_reception_kind == 'packed':
                    sources = line.package_id.step_tag_line_ids.source_package_id
                    converted_exports.update((sources & origin.fruit_tag_line_ids.package_id).ids)
        completed_production_ids = set(completed_productions.ids)
        tags = self.env['stock.quant.package'].search([
            '|', ('company_id', '=', company.id), '&', ('company_id', '=', False), ('id', 'in', traced_tags.ids),
            ('is_fruit_tag', '=', True), ('step_tag_kind', 'in', ['C', 'E']),
            ('step_tag_state', 'not in', ['created', 'void'])])
        parents = {}
        for line in repack_lines:
            parents.setdefault(line.target_package_id.id, set()).add(line.source_package_id.id)
        for tag in tags.filtered(lambda row: row.step_tag_kind == 'E'):
            production = tag.step_packing_production_id
            if production.id in completed_production_ids:
                production_days.setdefault(tag.id, production.date)
        tag_by_id = {tag.id: tag for tag in tags}
        origin_dates = {}

        def origin_day(tag, visiting=None):
            if tag.id in origin_dates:
                return origin_dates[tag.id]
            visiting = set(visiting or ())
            if tag.id in visiting:
                return False
            visiting.add(tag.id)
            days = [origin_day(tag_by_id[parent], visiting) for parent in parents.get(tag.id, ())
                    if parent in tag_by_id]
            days = [day for day in days if day]
            if days:
                day = min(days)
            elif tag.step_tag_kind == 'E' and tag.id in production_days:
                day = production_days[tag.id]
            elif tag.step_tag_kind == 'E' and tag.step_packing_production_id:
                day = tag.step_packing_production_id.date
            elif tag.step_tag_kind == 'E' and tag.id in packed_receipt_days:
                day = packed_receipt_days[tag.id]
            else:
                receipt = tag.step_process_reception_id
                day = self._dashboard_day(receipt.date_done if receipt.state == 'done' else False)
                day = day or self._dashboard_day(tag.received_at) or self._dashboard_day(tag.create_date)
            origin_dates[tag.id] = day
            return day

        for tag in tags:
            origin_day(tag)
        today = fields.Date.context_today(self)
        known_days = [day for day in [*origin_dates.values(), *productions.mapped('date')] if day and day <= today]
        anchor = max(known_days, default=today)
        season = self.env['step.temporada'].search([
            ('company_ids', 'in', company.ids), ('start_date', '<=', anchor), ('end_date', '>=', anchor)],
            order='start_date desc, id desc', limit=1)
        if not season:
            season = self.env['step.temporada'].search([
                ('company_ids', '=', False), ('start_date', '<=', anchor), ('end_date', '>=', anchor)],
                order='start_date desc, id desc', limit=1)
        if period == 'day':
            start = end = anchor
        elif period == 'week':
            start = anchor - timedelta(days=anchor.weekday())
            end = start + timedelta(days=6)
        elif period == 'month':
            start, end = fields.Date.start_of(anchor, 'month'), fields.Date.end_of(anchor, 'month')
        elif period == 'season':
            start, end = (season.start_date, season.end_date) if season else (None, None)

        def selected_day(day):
            return bool(day and start and end and start <= day <= end)

        def selected_tag(tag):
            return not species_id or tag.especie_id.id == species_id

        species = (tags.especie_id | productions.fruit_species_id | orders.line_ids.species_id).sorted('name')
        if species_id and species_id not in species.ids:
            # Do not accept inaccessible company/species combinations from RPC.
            raise ValidationError(_('La especie no tiene registros visibles en esta empresa.'))
        selected_productions = productions.filtered(lambda p: selected_day(p.date)
            and (not species_id or p.fruit_species_id.id == species_id
                 or species_id in p.step_packing_input_tag_ids.especie_id.ids))
        selected_orders = orders.filtered(lambda p: selected_day(p.week_start)
            and (not species_id or species_id in p.line_ids.species_id.ids))
        cohort = tags.filtered(lambda t: selected_tag(t) and selected_day(origin_dates[t.id]))
        roots = cohort.filtered(lambda t: t.id not in parents)
        received = roots.filtered(lambda t: t.step_tag_kind == 'C')
        exported = roots.filtered(lambda t: t.step_tag_kind == 'E' and t.id not in converted_exports)
        export_roots = tags.filtered(lambda t: t.step_tag_kind == 'E' and t.id not in parents and selected_tag(t))
        received_exports = export_roots.filtered(
            lambda t: t.id not in production_days and t.id not in converted_exports
            and selected_day(packed_receipt_days.get(t.id)))
        completed_selected = selected_productions & completed_productions
        stock_c = cohort.filtered(lambda t: t.step_tag_kind == 'C' and t.step_tag_state == 'validated')
        stock_e = cohort.filtered(lambda t: t.step_tag_kind == 'E' and t.step_tag_state == 'validated')
        # Shipment date comes from completed native stock movements; a later
        # liquidation or document edit must not move the shipment into a new day.
        dispatched = tags.filtered(lambda t: t.step_tag_kind == 'E'
            and t.step_tag_state in ('dispatched', 'liquidated') and selected_tag(t))
        moves = self.env['stock.move.line'].search(company_domain + [
            ('package_id', 'in', dispatched.ids), ('state', '=', 'done'),
            ('location_dest_id.usage', '=', 'customer')]) if dispatched else self.env['stock.move.line']
        dispatch_days = {}
        for move in moves:
            day = self._dashboard_day(move.date)
            dispatch_days[move.package_id.id] = max(day, dispatch_days.get(move.package_id.id, day))
        for tag in dispatched:
            if tag.id not in dispatch_days:
                shipments = tag.step_export_shipment_ids.filtered(
                    lambda s: s.company_id == company and s.state in ('dispatched', 'shipped', 'invoiced', 'settled'))
                dates = [day for day in shipments.mapped('date') if day]
                if dates:
                    dispatch_days[tag.id] = max(dates)
        shipped = dispatched.filtered(lambda t: selected_day(dispatch_days.get(t.id)))
        open_productions = selected_productions.filtered(lambda p: p.state in ('created', 'validated'))
        to_close = open_productions.filtered(lambda p: p.state == 'validated')
        to_validate = open_productions.filtered(lambda p: p.state == 'created')
        groups = {'received_kg': received, 'stock_input_kg': stock_c,
                  'received_export_kg': received_exports, 'shipped_kg': shipped,
                  'stock_export_kg': stock_e, 'export_kg': exported}
        kpis = {key: sum(records.mapped('step_actual_kg')) for key, records in groups.items()}
        # OT balances preserve the kilos at processing time, including the
        # original quantities of output tags later reduced by repacking.
        # Use the same native fields as Resumen de procesos.
        kpis['processed_kg'] = sum(completed_selected.mapped('step_packing_input_kg'))
        kpis['packing_export_kg'] = sum(completed_selected.mapped('step_packing_export_kg'))
        kpis['open_productions'] = len(open_productions)
        # Retain keys consumed by previous clients while replacing their UI.
        kpis['open_orders'] = len(selected_orders.filtered(lambda p: p.state in ('draft', 'validated')))
        kpis['input_kg'] = kpis['received_kg']
        actions = {key: {'type': 'ir.actions.act_window', 'name': _('Tarjas de Packing'),
                        'res_model': 'stock.quant.package', 'view_mode': 'list,form', 'views': [(False, 'list'), (False, 'form')],
                        'domain': [('id', 'in', records.ids)]} for key, records in groups.items()}
        summary = self.env['ir.actions.actions']._for_xml_id(
            'step_packing_operations.action_packing_production_summary')
        for key, label in (('processed_kg', _('Kilos procesados')),
                           ('packing_export_kg', _('Kilos exportación packing'))):
            actions[key] = dict(summary, name=label, domain=[('id', 'in', completed_selected.ids)])
        actions['open_productions'] = {'type': 'ir.actions.act_window', 'name': _('OT abiertas'),
            'res_model': 'step.packing.production', 'view_mode': 'list,form', 'views': [(False, 'list'), (False, 'form')],
            'domain': [('id', 'in', open_productions.ids)]}
        return {
            'company_name': company.display_name, 'kpis': kpis, 'actions': actions,
            'filters': {'period': period, 'date_from': fields.Date.to_string(start) or '',
                        'date_to': fields.Date.to_string(end) or '', 'species_id': species_id or ''},
            'species': [{'id': s.id, 'name': s.display_name} for s in species],
            'period_label': season.display_name if period == 'season' and season else '',
            'notice': _('No hay temporada con fechas para el último día con actividad. Seleccione un rango de fechas.')
                if period == 'season' and not season else '',
            'undated_shipments': len(dispatched.filtered(lambda t: t.id not in dispatch_days)),
            'attention': {
                'orders_without_materials': len(selected_orders.filtered(lambda p: p.state == 'validated' and not p.material_need_ids)),
                'productions_to_close': len(to_close), 'productions_to_validate': len(to_validate)},
            'recent_orders': [{'id': p.id, 'name': p.name, 'state': p.state,
                'state_label': dict(p._fields['state'].selection).get(p.state),
                'boxes': p.planned_boxes, 'kg': p.planned_kg} for p in selected_orders[:6]],
            'recent_productions': [self._dashboard_production_row(p) for p in selected_productions[:6]],
        }
