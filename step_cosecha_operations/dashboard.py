"""Read the operational harvest dashboard from its original company records."""
from datetime import datetime, time, timedelta, timezone
from math import isfinite
from zoneinfo import ZoneInfo

from odoo import api, fields, models, _
from odoo.exceptions import ValidationError
from odoo.tools import float_round


class HarvestCompany(models.Model):
    _inherit = 'res.company'

    harvest_hours_per_day = fields.Float(string='Horas por jornada de cosecha', default=8.0, required=True)

    @api.constrains('harvest_hours_per_day')
    def _check_harvest_hours_per_day(self):
        for company in self:
            if not isfinite(company.harvest_hours_per_day) or not 0 < company.harvest_hours_per_day <= 24:
                raise ValidationError(_('Las horas por jornada deben ser mayores que cero y no superar 24.'))


class HarvestSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    harvest_hours_per_day = fields.Float(related='company_id.harvest_hours_per_day', readonly=False)


class HarvestDashboard(models.Model):
    _inherit = 'step.cosecha.registry'

    harvest_actual_kilos = fields.Float(
        string='Kilos reales', compute='_compute_harvest_actual_kilos', store=True,
        digits='Product Unit of Measure',
    )

    @api.depends(
        'total_kilos', 'total_boxes', 'product_uom_id.category_id', 'tarja_kg',
        'tarja_registry_line.qty_kg', 'packaging_ids.step_export_kg_per_box',
    )
    def _compute_harvest_actual_kilos(self):
        count_category = self.env.ref('uom.product_uom_unit').category_id
        for order in self:
            if order.product_uom_id.category_id != count_category:
                order.harvest_actual_kilos = order.total_kilos
                continue
            # The contractor worksheet can be priced in boxes. The recorded
            # scale/capture weight or declared kilograms take precedence over an
            # estimate made from the current packaging master.
            captured = sum(order.tarja_registry_line.mapped('qty_kg'))
            estimate = order.total_boxes * order.packaging_ids.step_export_kg_per_box
            order.harvest_actual_kilos = float_round(
                captured or order.tarja_kg or estimate, precision_digits=2,
            )

    @api.model
    def _dashboard_period(self, period):
        labels = {'today': 'Hoy', 'yesterday': 'Ayer', '7': 'Últimos 7 días',
            '30': 'Últimos 30 días', '90': 'Últimos 90 días', 'all': 'Todo el histórico'}
        if period not in labels:
            raise ValidationError(_('Seleccione un período válido.'))
        if period == 'all':
            return [], [], labels[period]
        today = fields.Date.context_today(self)
        last = today if period != 'yesterday' else today - timedelta(days=1)
        first = last - timedelta(days=int(period) - 1) if period.isdigit() else last
        end = last + timedelta(days=1)
        tz = ZoneInfo(self.env.context.get('tz') or self.env.user.tz or 'UTC')

        def utc(day):
            value = datetime.combine(day, time.min, tzinfo=tz).astimezone(timezone.utc)
            return fields.Datetime.to_string(value.replace(tzinfo=None))

        return [('date', '>=', utc(first)), ('date', '<', utc(end))], [
            ('date', '>=', fields.Date.to_string(first)), ('date', '<', fields.Date.to_string(end))], labels[period]

    @api.model
    def _dashboard_master(self, model, ident):
        master = self.env[model]
        scope = ['|', ('company_id', '=', False), ('company_id', '=', self.env.company.id)] if 'company_id' in master._fields else []
        if ident:
            try:
                ident = int(ident)
            except (TypeError, ValueError):
                raise ValidationError(_('Seleccione un maestro disponible en esta empresa.'))
            if ident <= 0 or not master.search_count(scope + [('id', '=', ident)]):
                raise ValidationError(_('Seleccione un maestro disponible en esta empresa.'))
        return master.search(scope, order='name, id'), ident or False

    def _dashboard_metrics(self, use_usd=False):
        self.ensure_one()
        own = self.type_tarea == 'propio'
        lines, cost_field = self._harvest_worksheet_cost_lines()
        employees = lines.mapped('employee_id')
        if not employees:
            crew = self.salary_id if own else self.salary_id_contrac
            employees = crew.contract_line.mapped('employee_id')
        # Mobile orders may already have deliveries before attendance/costing
        # lines exist. Count native assignments and participants once; hours
        # remain the hours actually recorded on the worksheet.
        employees |= self.tarja_registry_line.mapped('employee_id')
        workers = len(employees)
        hours = sum((line.hrs or 0.0) + ((line.hrs_extra or 0.0) if own else 0.0) for line in lines)
        cost = harvesters_cost = other_cost = None
        missing_quote = False
        if self.state in ('costo', 'cont'):
            company_currency = self.harvest_company_currency_id
            harvesters_base = company_currency.round(sum(lines.mapped(cost_field)))
            other_base = company_currency.round(self.harvest_cost_base - harvesters_base)
            missing_quote = use_usd and bool(harvesters_base or other_base) and not self.harvest_usd_rate_date
            if not missing_quote:
                cost = self.harvest_cost_usd if use_usd else self.harvest_cost_base
                if not use_usd:
                    harvesters_cost, other_cost = harvesters_base, other_base
                elif not other_base:
                    harvesters_cost, other_cost = cost, 0.0
                else:
                    harvesters_cost = self.harvest_usd_id.round(harvesters_base / self.harvest_usd_rate)
                    # Allocate the rounding difference so the two visible sums match the native total.
                    other_cost = self.harvest_usd_id.round(cost - harvesters_cost)
        kilos = self.harvest_actual_kilos
        return {'workers': workers, 'hours': hours,
            'average_kg': kilos / hours * self.company_id.harvest_hours_per_day if hours > 0 else None,
            'harvesters_cost': harvesters_cost, 'other_cost': other_cost,
            'total_cost': cost, 'cost_per_kg': cost / kilos if cost is not None and kilos > 0 else None,
            'missing_quote': missing_quote}

    @api.model
    def _dashboard_totals(self, rows, hours_per_day, currency):
        hours = sum(row['hours'] for row in rows)
        measured = [row for row in rows if row['hours'] > 0]
        measured_hours = sum(row['hours'] for row in measured)
        costed = [row for row in rows if row['total_cost'] is not None]
        missing_quotes = sum(row['missing_quote'] for row in rows)
        cost = currency.round(sum(row['total_cost'] for row in costed)) if costed and not missing_quotes else None
        costed_kilos = sum(row['kilos'] for row in costed)
        return {
            'workers': sum(row['workers'] for row in rows),
            'hours': hours,
            'kilos': sum(row['kilos'] for row in rows),
            'average_kg': sum(row['kilos'] for row in measured) / measured_hours * hours_per_day if measured_hours else None,
            'harvesters_cost': currency.round(sum(row['harvesters_cost'] for row in costed)) if cost is not None else None,
            'other_cost': currency.round(sum(row['other_cost'] for row in costed)) if cost is not None else None,
            'total_cost': cost,
            'cost_per_kg': cost / costed_kilos if cost is not None and costed_kilos > 0 else None,
            'missing_quotes': missing_quotes,
        }

    @api.model
    def get_dashboard_data(self, days=None, period=None, species_id=False, farm_id=False, offset=0, currency='company'):
        if currency not in ('company', 'usd'):
            raise ValidationError(_('Seleccione una moneda válida.'))
        company_currency = self.env.company.currency_id
        use_usd = currency == 'usd'
        display_currency = self.env.ref('base.USD') if use_usd else company_currency
        period = str(period or ('all' if days == 0 else days if days is not None else 'today'))
        dates, reception_dates, label = self._dashboard_period(period)
        species, species_id = self._dashboard_master('step.especie', species_id)
        farms, farm_id = self._dashboard_master('step.fundo', farm_id)
        domain = [('company_id', '=', self.env.company.id)] + dates
        reception_domain = [('company_id', '=', self.env.company.id)] + reception_dates
        if farm_id:
            domain.append(('fundo_id', '=', farm_id))
            reception_domain.append(('registry_id.fundo_id', '=', farm_id))
        if species_id:
            for target, prefix in ((domain, ''), (reception_domain, 'registry_id.')):
                target.extend(['|', (prefix + 'especie_id', '=', species_id), '&',
                    (prefix + 'especie_id', '=', False),
                    (prefix + 'variedad_id.especie_id', '=', species_id)])
        orders = self.search(domain, order='date desc, id desc')
        count = len(orders)
        try:
            offset = max(0, int(offset))
        except (TypeError, ValueError):
            raise ValidationError(_('Página no válida.'))
        limit = 50
        if offset >= count:
            offset = max(0, ((count - 1) // limit) * limit)
        records = orders[offset:offset + limit]
        metrics = {order.id: {'kilos': order.harvest_actual_kilos, **order._dashboard_metrics(use_usd)}
                   for order in orders}
        totals = self._dashboard_totals(metrics.values(), self.env.company.harvest_hours_per_day, display_currency)
        reception = self.env['step.cosecha.recepcion']
        reception_totals = reception.read_group(reception_domain, ['total_kilos:sum', 'observed_count:sum'], [])
        reception_totals = reception_totals[0] if reception_totals else {}
        states = {key: self.search_count(domain + [('state', '=', key)]) for key in ('in', 'apro', 'costo', 'cont')}
        types = {key: self.search_count(domain + [('type_tarea', '=', key)]) for key in ('propio', 'contratista')}
        history = self.env['step.history.cosecha']
        history_domain = [('company_id', '=', self.env.company.id)] if 'company_id' in history._fields else []
        rows = []
        state_labels = dict(self._fields['state'].selection)
        type_labels = dict(self._fields['type_tarea'].selection)
        for record in records:
            rows.append({'id': record.id, 'name': record.display_name,
                'date': fields.Datetime.to_string(record.date) if record.date else False,
                'date_label': fields.Datetime.context_timestamp(record, record.date).strftime('%d-%m-%Y') if record.date else 'Sin fecha',
                'type': record.type_tarea, 'type_label': type_labels.get(record.type_tarea, ''),
                'state': record.state, 'state_label': state_labels.get(record.state, ''),
                'fundo': record.fundo_id.display_name or '',
                'species': (record.especie_id or record.variedad_id.especie_id).display_name or '',
                **metrics[record.id]})
        return {'company_name': self.env.company.display_name,
            'period': period, 'period_label': label, 'days': 0 if period == 'all' else int(period) if period.isdigit() else 1,
            'species': [{'id': row.id, 'name': row.display_name} for row in species],
            'farms': [{'id': row.id, 'name': row.display_name} for row in farms],
            'species_id': species_id, 'farm_id': farm_id,
            'hours_per_day': self.env.company.harvest_hours_per_day,
            'can_configure': self.env.user.has_group('base.group_system'),
            'currency': currency,
            'company_currency_name': company_currency.name,
            'currency_symbol': display_currency.symbol,
            'currency_name': display_currency.name,
            'currency_digits': display_currency.decimal_places,
            'totals': totals,
            'kpis': {'records': count, 'kilos': totals['kilos'],
                'boxes': sum(orders.mapped('total_boxes')),
                'cost_per_kg': totals['cost_per_kg'],
                'received': self.search_count(domain + [('cos_recibida', '=', True)]),
                'pending_receipt': self.search_count(domain + [('type_tarea', '=', 'contratista'),
                    ('state', '=', 'cont'), ('cos_recibida', '=', False)]),
                'history': history.search_count(history_domain)},
            'states': states, 'types': types, 'recent': rows, 'offset': offset, 'limit': limit,
            'receptions': reception.search_count(reception_domain),
            'reception_in_progress': reception.search_count(reception_domain + [('state', 'in', ('draft', 'progress'))]),
            'reception_quality_alerts': reception_totals.get('observed_count', 0) or 0,
            'reception_kilos': reception_totals.get('total_kilos', 0.0) or 0.0,
            'locations': self.env['step.cosecha.ubicacion'].search_count([('company_id', '=', self.env.company.id)]),
            'processes': self.env['step.cosecha.proceso'].search_count([('company_id', '=', self.env.company.id)])}
