from datetime import date
from unittest.mock import patch

from odoo import fields, Command
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import TransactionCase, tagged
from odoo.tests.common import new_test_user


@tagged('post_install', '-at_install')
class HarvestDashboardCase(TransactionCase):
    def setUp(self):
        super().setUp()
        self.company = self.env['res.company'].create({'name': 'Private T234 harvest',
            'gratifica': 0, 'step_seguro': 0, 'step_feriado': 0, 'step_ias': 0,
            'sema_corrida_legal': False})
        self.env = self.env(context=dict(self.env.context, allowed_company_ids=self.company.ids, tz='America/Santiago'))
        self.registry = self.env['step.cosecha.registry']
        self.kg = self.env.ref('uom.product_uom_kgm')
        self.farm = self.env['step.fundo'].create({'name': 'Private T234 farm', 'company_id': self.company.id})
        self.species = self.env['step.especie'].create({'name': 'Private T234 fruit',
            'type_especie': 'frutal', 'group_especie': 'baya', 'company_id': self.company.id})
        self.tariff = self.env['product.pricelist'].create({'name': 'Private T234 rate',
            'currency_id': self.company.currency_id.id, 'company_id': self.company.id,
            'cosecha': True, 'group_type': 'propio', 'especie_id': self.species.id})

    def harvest(self, **values):
        return self.registry.create({'name': 'Private T234 order', 'company_id': self.company.id,
            'type_tarea': 'propio', 'product_uom_id': self.kg.id, 'date': '2026-11-24 12:00:00',
            'fundo_id': self.farm.id, 'pricelist_id': self.tariff.id, **values})

    def dashboard(self, **values):
        with patch.object(fields.Date, 'context_today', return_value=date(2026, 11, 24)):
            return self.registry.get_dashboard_data(**values)

    def test_costed_activities_add_native_cost_once_to_the_linked_harvest_order(self):
        order, alternate = self.harvest(state='costo'), self.harvest(state='costo')
        activities = self.env['step.tarja']
        link = {'step_is_harvest_activity': True, 'step_harvest_registry_id': order.id}
        with self.assertRaises(ValidationError), self.cr.savepoint():
            activities.create({'step_is_harvest_activity': True})

        own = activities.create({'tarja_type': 'propio', 'salary_id': False, **link,
            'tarja_line': [Command.create({'quantity': 1, 'tarifa': 250})]})
        contractor = activities.create({'tarja_type': 'contratista', 'salary_id_contrac': False,
            'partner_id': False, **link, 'tarja_cost_line': [Command.create({'quantity': 2, 'tarifa': 300})]})
        foreign = self.env['res.company'].create({'name': 'QA274 Empresa ajena'})
        foreign_order = self.harvest(company_id=foreign.id)
        with self.assertRaises(ValidationError), self.cr.savepoint():
            own.step_harvest_registry_id = foreign_order

        self.assertFalse(order.harvest_activity_cost)
        own.action_auto()
        contractor.action_auto()
        self.assertFalse(order.harvest_activity_cost)
        (own | contractor).action_costeo()
        self.assertEqual(order.harvest_activity_cost, 850)
        self.assertEqual(order.harvest_cost_base, 850)
        self.assertEqual(order._dashboard_metrics()['total_cost'], 850)
        (own | contractor).action_costeo()
        self.assertEqual(order.harvest_activity_cost, 850)
        contractor.step_harvest_registry_id = alternate
        self.assertEqual((order.harvest_activity_cost, alternate.harvest_activity_cost), (250, 600))
        contractor.action_to_costeo()
        self.assertFalse(alternate.harvest_activity_cost)
        own.state = 'conta'
        with self.assertRaises(UserError), self.cr.savepoint():
            own.write({'step_is_harvest_activity': False, 'step_harvest_registry_id': False})
        self.assertFalse((own | contractor).invoice_id)

    def test_machinery_cost_is_linked_once_and_converted_on_the_usage_date(self):
        self.company.currency_id = self.env.ref('base.CLP')
        order, alternate = self.harvest(state='costo'), self.harvest(state='costo')
        usd = self.env.ref('base.USD')
        self.env['res.currency.rate'].create([
            {'name': '2026-11-24', 'currency_id': usd.id, 'company_id': self.company.id, 'rate': 0.002},
            {'name': '2026-11-25', 'currency_id': usd.id, 'company_id': self.company.id, 'rate': 0.001},
        ])
        fuel = self.env['product.template'].create({'name': 'T278 private fuel', 'standard_price': 1000})
        brand = self.env['fleet.vehicle.model.brand'].create({'name': 'T278 private machinery'})
        model = self.env['fleet.vehicle.model'].create({'brand_id': brand.id, 'name': 'T278 private tractor'})
        vehicle = self.env['fleet.vehicle'].create({
            'model_id': model.id, 'company_id': self.company.id, 'es_maquina': True,
            'step_product_id': fuel.id,
        })
        usage = self.env['step.hrs.machinery'].create({
            'date': '2026-11-25', 'company_id': self.company.id,
            'step_harvest_registry_id': order.id,
            'hrs_machinery_line': [Command.create({
                'machinery_ids': vehicle.id, 'hrs_maquina': 10, 'lrts_combustible': 3,
            })],
        })
        usage.action_progress()
        usage.action_listo()
        self.assertFalse(order.harvest_machinery_cost)
        usage.action_cost()
        self.assertEqual(usage.total_cost, 3000)
        self.assertEqual(usage.machinery_usd_rate_date, date(2026, 11, 25))
        self.assertEqual(usage.machinery_cost_usd, 3)
        self.assertEqual(order.harvest_machinery_cost, 3000)
        self.assertEqual(order._dashboard_metrics()['total_cost'], 3000)
        self.assertEqual(order.harvest_cost_usd, 6)
        usage.action_cost()
        self.assertEqual(order.harvest_cost_base, 3000)
        usage.step_harvest_registry_id = alternate
        self.assertEqual((order.harvest_machinery_cost, alternate.harvest_machinery_cost), (0, 3000))
        usage.action_draft()
        self.assertFalse(alternate.harvest_machinery_cost)

        foreign = self.env['res.company'].create({'name': 'T278 private foreign company'})
        foreign_order = self.harvest(company_id=foreign.id)
        with self.assertRaises(ValidationError), self.cr.savepoint():
            usage.step_harvest_registry_id = foreign_order
        usage.state = 'accounted'
        with self.assertRaises(UserError), self.cr.savepoint():
            usage.step_harvest_registry_id = False

    def test_dashboard_separates_harvesters_and_other_costs_in_rows_and_totals(self):
        self.company.currency_id = self.env.ref('base.CLP')
        usd = self.env.ref('base.USD')
        self.env['res.currency.rate'].create({
            'name': '2026-11-24', 'currency_id': usd.id, 'company_id': self.company.id, 'rate': 0.002,
        })
        worker = self.env['hr.employee'].create({'name': 'T280 private worker', 'company_id': self.company.id})
        order = self.harvest(state='costo', tarja_kg=120, registry_line=[
            Command.create({'employee_id': worker.id, 'hrs': 4, 'sueldo_base': 1000}),
        ])
        self.env['step.tarja'].create({
            'tarja_type': 'contratista', 'salary_id_contrac': False, 'partner_id': False,
            'step_is_harvest_activity': True, 'step_harvest_registry_id': order.id,
            'tarja_cost_line': [Command.create({'quantity': 1, 'tarifa': 500})], 'state': 'costo',
        })
        for currency, expected in (('company', (1000, 500, 1500)), ('usd', (2, 1, 3))):
            dashboard = self.dashboard(currency=currency)
            row, = dashboard['recent']
            for values in (row, dashboard['totals']):
                self.assertEqual(tuple(values[key] for key in ('harvesters_cost', 'other_cost', 'total_cost')), expected)
                self.assertAlmostEqual(values['cost_per_kg'], expected[2] / 120)
            self.assertEqual(dashboard['kpis']['cost_per_kg'], dashboard['totals']['cost_per_kg'])

    def test_today_and_yesterday_are_bounded_local_calendar_days(self):
        yesterday = self.harvest(date='2026-11-24 02:59:59')
        today = self.harvest(date='2026-11-24 03:00:00')
        self.harvest(date='2026-11-25 03:00:00')
        self.assertEqual([r['id'] for r in self.dashboard()['recent']], today.ids)
        self.assertEqual(self.dashboard()['recent'][0]['date_label'], '24-11-2026')
        self.assertEqual([r['id'] for r in self.dashboard(period='yesterday')['recent']], yesterday.ids)
        self.assertEqual(self.dashboard(period='all')['kpis']['records'], 3)
        with self.assertRaises(ValidationError):
            self.dashboard(period='invalid')

    def test_filters_combine_native_species_and_farm_in_the_active_company(self):
        wanted = self.harvest(tarja_kg=12)
        other_farm = self.farm.copy({'name': 'Private other farm'})
        self.harvest(fundo_id=other_farm.id, tarja_kg=99)
        foreign = self.env['res.company'].create({'name': 'Private foreign T234'})
        self.harvest(company_id=foreign.id, tarja_kg=999)
        data = self.dashboard(species_id=self.species.id, farm_id=self.farm.id)
        self.assertEqual([row['id'] for row in data['recent']], wanted.ids)
        self.assertEqual(data['kpis']['kilos'], 12)
        self.assertEqual(sum(data['states'].values()), 1)
        foreign_farm = self.env['step.fundo'].create({'name': 'Private foreign farm', 'company_id': foreign.id})
        with self.assertRaises(ValidationError):
            self.dashboard(farm_id=foreign_farm.id)

    def test_workers_hours_and_native_costs_do_not_rewrite_original_lines(self):
        employee = self.env['hr.employee'].create({'name': 'Private T234 worker', 'company_id': self.company.id})
        order = self.harvest(state='costo', tarja_kg=120, registry_line=[
            Command.create({'employee_id': employee.id, 'hrs': 4, 'sueldo_base': 1000}),
            Command.create({'employee_id': employee.id, 'hrs': 2, 'sueldo_base': 500}),
        ])
        self.env.flush_all()
        self.env.cr.execute('SELECT id, hrs, tarifa, sueldo_base FROM step_cosecha_registry_line WHERE registry_id=%s ORDER BY id', [order.id])
        before = self.env.cr.fetchall()
        row = self.dashboard()['recent'][0]
        self.assertEqual(row['workers'], 1)
        self.assertEqual(row['hours'], 6)
        self.assertAlmostEqual(row['average_kg'], 160)
        self.assertEqual(row['total_cost'], 1500)
        self.assertAlmostEqual(row['cost_per_kg'], 12.5)
        self.env.flush_all()
        self.env.cr.execute('SELECT id, hrs, tarifa, sueldo_base FROM step_cosecha_registry_line WHERE registry_id=%s ORDER BY id', [order.id])
        self.assertEqual(self.env.cr.fetchall(), before)

    def test_harvest_without_a_tariff_uses_its_native_variety_species(self):
        group = self.env['step.grupo.variedad'].create({'name': 'Private T234 group',
            'especie_id': self.species.id, 'company_id': self.company.id})
        variety = self.env['step.variedad'].create({'name': 'Private T234 variety',
            'cod_variedad': 'T234-P', 'especie_id': self.species.id,
            'grupo_variedad_id': group.id, 'company_id': self.company.id})
        order = self.harvest(pricelist_id=False, variedad_id=variety.id)
        self.assertFalse(order.especie_id)
        row = self.dashboard(species_id=self.species.id)['recent'][0]
        self.assertEqual(row['id'], order.id)
        self.assertEqual(row['species'], self.species.display_name)

    def test_contractor_uses_native_tarjas_hours_and_costs(self):
        workers = self.env['hr.employee'].create([{'name': 'Private T234 contractor '+str(i),
            'company_id': self.company.id} for i in range(2)])
        order = self.harvest(type_tarea='contratista', pricelist_id=False, state='costo',
            registry_tarja_line=[Command.create({'employee_id': worker.id, 'quantity': 100,
                'tarifa': 10, 'hrs': 8, 'harvest_bonus': 250}) for worker in workers])
        row = order._dashboard_metrics()
        self.assertEqual(row['workers'], 2)
        self.assertEqual(row['hours'], 16)
        self.assertEqual(row['average_kg'], 100)
        self.assertEqual(row['total_cost'], 2500)
        self.assertEqual(row['cost_per_kg'], 12.5)

    def test_box_orders_use_real_weight_in_the_dashboard(self):
        box = self.env.ref('uom.product_uom_unit')
        product = self.env['product.product'].create({'name': 'Private T262 fruit'})
        packaging = self.env['product.packaging'].create({
            'name': 'Private T262 crate', 'product_id': product.id, 'qty': 1,
            'step_packaging_group': 'harvest', 'step_export_kg_per_box': 3.5,
        })
        worker = self.env['hr.employee'].create({'name': 'Private T262 worker', 'company_id': self.company.id})
        orders = self.registry.browse()
        for boxes, kg in [(129, 0), (182, 637), (166, 0), (145, 507.5)]:
            orders |= self.harvest(
                type_tarea='contratista', product_uom_id=box.id, packaging_ids=packaging.id,
                pricelist_id=False, state='costo', tarja_cajas=boxes, tarja_kg=kg,
                registry_tarja_line=[Command.create({
                    'employee_id': worker.id, 'quantity': boxes, 'tarifa': 1650,
                    'hrs': 8, 'harvest_bonus': 1000,
                })],
            )
        self.assertEqual(orders.mapped('total_kilos'), [129, 182, 166, 145])
        self.assertEqual(orders.mapped('harvest_actual_kilos'), [451.5, 637, 581, 507.5])
        data = self.dashboard()
        self.assertEqual((data['kpis']['boxes'], data['kpis']['kilos']), (622, 2177))
        row = next(row for row in data['recent'] if row['id'] == orders[0].id)
        self.assertEqual((row['kilos'], row['average_kg'], row['total_cost']), (451.5, 451.5, 213850))
        self.assertAlmostEqual(row['cost_per_kg'], 213850 / 451.5)

        orders[0].tarja_kg = 448.75
        self.assertEqual(orders[0].harvest_actual_kilos, 448.75)
        orders[0].tarja_registry_line = [Command.create({
            'employee_id': worker.id, 'qty_caja': 129, 'qty_kg': 449.75,
        })]
        self.assertEqual(orders[0].harvest_actual_kilos, 449.75)
        packaging.step_export_kg_per_box = 4
        self.assertEqual(orders[2].harvest_actual_kilos, 664)
        self.assertEqual(orders[3].harvest_actual_kilos, 507.5)
        orders[2].packaging_ids = False
        self.assertEqual(orders[2].harvest_actual_kilos, 0)

    def test_zero_bases_and_uncosted_orders_do_not_invent_ratios(self):
        order = self.harvest()
        row = order._dashboard_metrics()
        self.assertIsNone(row['average_kg'])
        self.assertIsNone(row['total_cost'])
        self.assertIsNone(row['cost_per_kg'])
        order.state = 'costo'
        self.assertEqual(order._dashboard_metrics()['total_cost'], 0)
        self.assertIsNone(order._dashboard_metrics()['cost_per_kg'])

    def test_usd_costs_use_local_operation_day_and_sum_converted_orders(self):
        self.company.currency_id = self.env.ref('base.CLP')
        usd = self.env.ref('base.USD')
        rates = self.env['res.currency.rate']
        rates.create([
            {'currency_id': usd.id, 'company_id': self.company.id, 'name': '2026-11-27', 'rate': 0.001},
            {'currency_id': usd.id, 'company_id': self.company.id, 'name': '2026-11-29', 'rate': 0.002},
        ])
        worker = self.env['hr.employee'].create({
            'name': 'Private USD costing worker', 'company_id': self.company.id,
        })
        contractor = self.harvest(
            type_tarea='contratista', date='2026-11-29 00:00:00', pricelist_id=False,
            registry_tarja_line=[Command.create({
                'employee_id': worker.id, 'quantity': 110, 'tarifa': 1500, 'harvest_bonus': 8450,
            })],
        )
        own = self.harvest(
            date='2026-11-29 14:00:00', pricelist_id=False,
            registry_line=[Command.create({'employee_id': worker.id, 'sueldo_base': 2500})],
        )
        self.assertEqual(contractor.harvest_cost_base, 173450)
        self.assertEqual(contractor.harvest_usd_rate_date, date(2026, 11, 27))
        self.assertEqual(contractor.harvest_usd_rate, 1000)
        self.assertAlmostEqual(contractor.harvest_cost_usd, 173.45)
        self.assertEqual(own.harvest_usd_rate_date, date(2026, 11, 29))
        self.assertEqual(own.harvest_cost_usd, 5)
        total, = self.registry._read_group(
            [('id', 'in', (contractor | own).ids)], [], ['harvest_cost_usd:sum'],
        )
        self.assertAlmostEqual(total[0], 178.45)
        contractor.registry_tarja_line.harvest_bonus = 8600
        self.assertEqual(contractor.harvest_cost_usd, 173.6)

    def test_usd_costs_refresh_when_a_native_rate_is_added_corrected_or_removed(self):
        self.company.currency_id = self.env.ref('base.CLP')
        usd = self.env.ref('base.USD')
        rates = self.env['res.currency.rate']
        rates.search([('currency_id', '=', usd.id), ('company_id', '=', False)]).unlink()
        rates.create([
            {'currency_id': usd.id, 'company_id': self.company.id, 'name': '2026-11-17', 'rate': 0.003},
            {'currency_id': usd.id, 'company_id': self.company.id, 'name': '2026-11-30', 'rate': 0.002},
        ])
        worker = self.env['hr.employee'].create({
            'name': 'Private USD rate worker', 'company_id': self.company.id,
        })
        order = self.harvest(pricelist_id=False, registry_line=[
            Command.create({'employee_id': worker.id, 'sueldo_base': 2500}),
        ])
        self.assertFalse(order.harvest_usd_rate_date)
        self.assertFalse(order.harvest_cost_usd)
        rate = rates.create({
            'currency_id': usd.id, 'company_id': self.company.id, 'name': '2026-11-24', 'rate': 0.001,
        })
        self.assertEqual(order.harvest_usd_rate_date, date(2026, 11, 24))
        self.assertEqual(order.harvest_cost_usd, 2.5)
        rate.rate = 0.002
        self.assertEqual(order.harvest_cost_usd, 5)
        rate.unlink()
        self.assertFalse(order.harvest_usd_rate_date)
        self.assertFalse(order.harvest_cost_usd)

    def test_mobile_orders_count_native_crew_and_delivery_workers_without_inventing_hours(self):
        workers = self.env['hr.employee'].create([{'name': 'Private T234 crew '+str(i),
            'company_id': self.company.id} for i in range(3)])
        crew = self.env['hr.salary.custom'].create({'name': 'Private T234 native crew',
            'group_type': 'propio', 'company_id': self.company.id,
            'contract_line': [Command.create({'employee_id': worker.id, 'hours': 8}) for worker in workers]})
        order = self.harvest(salary_id=crew.id, tarja_registry_line=[
            Command.create({'employee_id': workers[0].id, 'qty_kg': 3}),
            Command.create({'employee_id': workers[0].id, 'qty_kg': 4})])
        self.assertEqual(order._dashboard_metrics()['workers'], 3)
        self.assertEqual(order._dashboard_metrics()['hours'], 0)
        self.assertIsNone(order._dashboard_metrics()['average_kg'])
        order.salary_id = False
        self.assertEqual(order._dashboard_metrics()['workers'], 1)
        order.salary_id = crew
        order.registry_line = [Command.create({'employee_id': workers[1].id, 'hrs': 4})]
        self.assertEqual(order._dashboard_metrics()['workers'], 2)
        self.assertEqual(order._dashboard_metrics()['hours'], 4)

    def test_daily_hours_are_configurable_per_company_and_validated(self):
        self.assertEqual(self.company.harvest_hours_per_day, 8)
        settings = self.env['res.config.settings'].create({'company_id': self.company.id})
        settings.harvest_hours_per_day = 7.5
        self.assertEqual(self.company.harvest_hours_per_day, 7.5)
        for hours in (0, -1, 25):
            with self.assertRaises(ValidationError), self.cr.savepoint():
                self.company.harvest_hours_per_day = hours

    def test_table_pages_beyond_the_old_eight_rows_and_counts_all_matches(self):
        for i in range(51):
            self.harvest(name='Private order '+str(i))
        first = self.dashboard()
        second = self.dashboard(offset=50)
        self.assertEqual(first['kpis']['records'], 51)
        self.assertEqual(len(first['recent']), 50)
        self.assertEqual(len(second['recent']), 1)
        self.assertFalse({r['id'] for r in first['recent']} & {r['id'] for r in second['recent']})

    def test_currency_and_weighted_totals_cover_every_filtered_order(self):
        self.company.currency_id = self.env.ref('base.CLP')
        self.env['res.currency.rate'].create([
            {'currency_id': self.env.ref('base.USD').id, 'company_id': self.company.id,
             'name': '2026-11-23', 'rate': 0.001},
            {'currency_id': self.env.ref('base.USD').id, 'company_id': self.company.id,
             'name': '2026-11-24', 'rate': 0.002},
        ])
        worker = self.env['hr.employee'].create({'name': 'Private dashboard totals',
                                                'company_id': self.company.id})
        other_farm = self.farm.copy({'name': 'Private excluded dashboard farm'})
        base = {'type_tarea': 'contratista', 'state': 'costo', 'pricelist_id': False}
        for day, kilos, hours, price in [(23, 100, 8, 5), (24, 300, 12, 4)]:
            self.harvest(**base, date=f'2026-11-{day} 12:00:00',
                         registry_tarja_line=[Command.create({
                             'employee_id': worker.id, 'quantity': kilos, 'hrs': hours, 'tarifa': price,
                         })])
        self.harvest(tarja_kg=50)
        self.harvest(fundo_id=other_farm.id, tarja_kg=999)

        pesos = self.dashboard(period='all', farm_id=self.farm.id)
        dollars = self.dashboard(period='all', farm_id=self.farm.id, currency='usd')
        self.assertEqual((pesos['currency_name'], dollars['currency_name']), ('CLP', 'USD'))
        self.assertEqual((pesos['totals']['workers'], pesos['totals']['hours'], pesos['totals']['kilos']),
                         (2, 20, 450))
        self.assertEqual(pesos['totals']['average_kg'], 160)
        self.assertEqual(pesos['totals']['total_cost'], 1700)
        self.assertAlmostEqual(pesos['totals']['cost_per_kg'], 4.25)
        self.assertAlmostEqual(dollars['totals']['total_cost'], 2.90)
        self.assertAlmostEqual(dollars['kpis']['cost_per_kg'], 2.90 / 400)
        self.assertAlmostEqual(next(row for row in dollars['recent'] if row['kilos'] == 100)['total_cost'], 0.50)
        self.assertIsNone(next(row for row in dollars['recent'] if row['kilos'] == 50)['total_cost'])
        with self.assertRaises(ValidationError):
            self.dashboard(currency='invalid')

    def test_missing_exchange_rate_keeps_usd_totals_unavailable(self):
        self.company.currency_id = self.env.ref('base.CLP')
        self.env['res.currency.rate'].create({
            'currency_id': self.env.ref('base.USD').id, 'company_id': self.company.id,
            'name': '2026-11-23', 'rate': 0.001,
        })
        for operation_day in ('2026-11-24', '2099-01-05'):
            self.harvest(type_tarea='contratista', state='costo', pricelist_id=False,
                         date=operation_day + ' 12:00:00',
                         registry_tarja_line=[Command.create({'quantity': 100, 'hrs': 8, 'tarifa': 20})])
        dollars = self.dashboard(period='all', currency='usd')
        self.assertEqual(dollars['totals']['missing_quotes'], 1)
        self.assertIsNone(dollars['totals']['total_cost'])
        self.assertIsNone(dollars['kpis']['cost_per_kg'])
        self.assertAlmostEqual(dollars['recent'][1]['total_cost'], 2.0)
        self.assertIsNone(dollars['recent'][0]['total_cost'])
        self.assertAlmostEqual(self.dashboard(period='all')['totals']['total_cost'], 4000)

    def test_portal_cannot_query_the_harvest_dashboard(self):
        portal = new_test_user(self.env, login='private_t234_portal', groups='base.group_portal')
        with self.assertRaises(AccessError):
            self.registry.with_user(portal).get_dashboard_data()
