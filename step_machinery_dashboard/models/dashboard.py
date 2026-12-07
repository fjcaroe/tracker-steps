from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError


PERIODS = ('all', 'today', 'yesterday', '7', '30', '90')
RECENT_ORDERS_LIMIT = 6


class MachineryDashboard(models.Model):
    _inherit = 'step.hrs.machinery'

    @api.model
    def get_machinery_dashboard(self, period='all', category_id=False, currency='company'):
        if period not in PERIODS or currency not in ('company', 'usd'):
            raise ValidationError(_('Seleccione un período y una moneda válidos.'))

        company = self.env.company
        display_currency = self.env.ref('base.USD') if currency == 'usd' else company.currency_id
        date_domain = []
        if period != 'all':
            today = fields.Date.context_today(self)
            last = today - timedelta(days=1) if period == 'yesterday' else today
            first = last - timedelta(days=int(period) - 1) if period.isdigit() else last
            date_domain = [('date', '>=', first), ('date', '<=', last)]

        vehicles = self.env['fleet.vehicle']
        vehicle_domain = [('es_maquina', '=', True), ('company_id', 'in', [False, company.id])]
        category_field = 'model_id.category_id'
        categories = self.env['fleet.vehicle.model.category']
        can_read_vehicles = vehicles.has_access('read')
        if can_read_vehicles and categories.has_access('read'):
            categories = vehicles.with_context(active_test=False).search(vehicle_domain).mapped(category_field)
        if category_id and category_id not in categories.ids:
            raise ValidationError(_('Seleccione una categoría de maquinaria disponible.'))

        order_domain = [('company_id', '=', company.id), *date_domain]
        line_domain = [('company_id', '=', company.id), *date_domain]
        if category_id:
            category_domain = [('machinery_ids.model_id.category_id', '=', category_id)]
            order_domain.append(('hrs_machinery_line', 'any', category_domain))
            line_domain.extend(category_domain)
            vehicle_domain.append((category_field, '=', category_id))

        state_counts = dict(self._read_group(order_domain, ['state'], ['__count']))
        orders = self.search(order_domain, limit=RECENT_ORDERS_LIMIT)
        lines = self.env['step.hrs.machinery.line']
        groups = lines._read_group(
            [*line_domain, ('machinery_id', 'in', orders.ids)],
            ['machinery_id', 'machinery_ids'],
            ['lrts_combustible:sum', 'hrs_maquina:sum', 'fuel_total_cost:sum', 'total_machine_cost:sum'],
        )
        machine_names = {}
        if can_read_vehicles:
            visible_machines = vehicles.with_context(active_test=False).search(
                [('id', 'in', [group[1].id for group in groups])],
            )
            machine_names = {machine.id: machine.display_name for machine in visible_machines}
        rank = {order.id: idx for idx, order in enumerate(orders)}
        recent = []
        for order, machine, liters, hours, fuel, total in sorted(
            groups, key=lambda group: (rank[group[0].id], group[1].id),
        ):
            liters, hours, fuel, total = (value or 0.0 for value in (liters, hours, fuel, total))
            if display_currency != company.currency_id:
                fuel, total = self._dashboard_convert_costs(order, display_currency, fuel, total)
            recent.append({
                'order_id': order.id, 'order': order.ot_number or order.name,
                'machine_id': machine.id, 'machine': machine_names.get(machine.id, _('Sin acceso a la maquinaria')),
                'liters': liters, 'hours': hours, 'fuel': fuel,
                'other': display_currency.round(total - fuel) if total is not None else None,
                'total': total, 'cost_per_hour': total / hours if hours and total is not None else None,
                'liters_per_hour': liters / hours if hours else None,
            })

        liters = sum(row['liters'] for row in recent)
        hours = sum(row['hours'] for row in recent)
        missing_rates = any(row['total'] is None for row in recent)
        totals = {
            key: None if missing_rates else display_currency.round(sum(row[key] for row in recent))
            for key in ('fuel', 'other', 'total')
        }
        totals.update(
            liters=liters, hours=hours,
            cost_per_hour=totals['total'] / hours if hours and not missing_rates else None,
            liters_per_hour=liters / hours if hours else None,
        )
        return {
            'categories': categories.sorted('name').read(['name']),
            'currency_name': display_currency.name,
            'company_currency_name': company.currency_id.name,
            'missing_rates': missing_rates,
            'total': sum(state_counts.values()),
            'draft': state_counts.get('draft', 0),
            'progress': state_counts.get('progress', 0),
            'done': sum(state_counts.get(state, 0) for state in ('done', 'costed', 'accounted')),
            'lines': lines.search_count(line_domain),
            'vehicles': vehicles.search_count(vehicle_domain) if can_read_vehicles else 0,
            'realCosts': self.env['real.cost.machinery'].search_count(
                [('company_id', '=', company.id), *date_domain],
            ),
            'recent': recent, 'totals': totals,
        }

    @api.model
    def _dashboard_convert_costs(self, order, currency, fuel, total):
        company = order.company_id
        quotation = self.env['res.currency.rate'].sudo().search([
            ('currency_id', '=', currency.id), ('name', '<=', order.date),
            ('name', '>=', order.date - timedelta(days=6)),
            ('company_id', 'in', [False, company.root_id.id]),
        ], order='name desc, company_id.id, id desc', limit=1)
        source = company.currency_id
        rate = quotation.rate / source._get_rates(company.root_id, order.date)[source.id] if quotation else 0.0
        if not rate and (fuel or total):
            return None, None
        return currency.round(fuel * rate), currency.round(total * rate)
