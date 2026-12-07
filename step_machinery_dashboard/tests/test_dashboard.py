"""Check the machinery menu, form and dashboard with native records."""
from datetime import timedelta

from lxml import etree
from odoo import Command, fields
from odoo.tests.common import TransactionCase, new_test_user, tagged


def verify_dashboard(env):
    action = env.ref('step_operations_ui.action_machinery_dashboard')
    assert action.tag == 'step_operations_ui.machinery_dashboard'
    menu = env.ref('step_operations_ui.menu_machinery_dashboard')
    orders = env['step.hrs.machinery']
    form = etree.fromstring(orders.get_view(view_type='form')['arch'])
    assert form.xpath('.//field[@name="hrs_machinery_line"]')
    user = new_test_user(env, login='qa.t296.machinery',
                         groups='base.group_user,fleet.fleet_group_manager',
                         company_id=env.company.id, company_ids=[(6, 0, env.company.ids)])
    allowed_machinery_profile = env.ref('step_agricultural_access.group_app_machinery', raise_if_not_found=False)
    if allowed_machinery_profile:
        user.write({'groups_id': [Command.link(allowed_machinery_profile.id)]})
    assert menu.id in env['ir.ui.menu'].with_user(user)._visible_menu_ids()
    company = env.company
    orders = orders.with_user(user).with_context(allowed_company_ids=company.ids)
    brand = env['fleet.vehicle.model.brand'].create({'name': 'T296 prueba'})
    category = env['fleet.vehicle.model.category'].create({'name': 'T296 maquinaria'})
    model = env['fleet.vehicle.model'].create({
        'name': 'T296 campo', 'brand_id': brand.id, 'category_id': category.id,
    })
    machine = env['fleet.vehicle'].create({
        'model_id': model.id, 'company_id': company.id, 'es_maquina': True,
    })
    today = fields.Date.context_today(orders)
    usage = env['step.hrs.machinery'].create({'date': today, 'company_id': company.id})
    lines = env['step.hrs.machinery.line']
    for liters, hours, fuel, total in [(55, 7, 55000, 85000), (25, 3, 25000, 35000)]:
        lines.create({
            'machinery_id': usage.id, 'machinery_ids': machine.id,
            'lrts_combustible': liters, 'hrs_maquina': hours,
            'fuel_total_cost': fuel, 'total_machine_cost': total,
        })
    data = orders.get_machinery_dashboard(period='today', category_id=category.id)
    row, = data['recent']
    assert (row['order_id'], row['machine_id']) == (usage.id, machine.id)
    assert [row[key] for key in ('liters', 'hours', 'fuel', 'other', 'total',
                                 'cost_per_hour', 'liters_per_hour')] == [
        80, 10, 80000, 40000, 120000, 12000, 8,
    ]
    assert data['total'] == 1 and data['lines'] == 2
    assert not orders.get_machinery_dashboard(period='yesterday', category_id=category.id)['recent']
    usage.date = today - timedelta(days=6)
    assert orders.get_machinery_dashboard(period='7', category_id=category.id)['recent']
    usage.date = today - timedelta(days=7)
    assert not orders.get_machinery_dashboard(period='7', category_id=category.id)['recent']
    assert orders.get_machinery_dashboard(period='30', category_id=category.id)['recent']
    usd = env.ref('base.USD')
    if company.currency_id == env.ref('base.CLP'):
        rates = env['res.currency.rate']
        rate = rates.search([('currency_id', '=', usd.id), ('company_id', '=', company.root_id.id),
                             ('name', '=', usage.date)])
        if rate:
            rate.rate = 0.001
        else:
            rates.create({'currency_id': usd.id, 'company_id': company.root_id.id,
                          'name': usage.date, 'rate': 0.001})
        dollars = orders.get_machinery_dashboard(category_id=category.id, currency='usd')
        row, = dollars['recent']
        assert dollars['currency_name'] == 'USD' and (row['fuel'], row['other'], row['total']) == (80, 40, 120)
    lines.search([('machinery_id', '=', usage.id)]).write({'hrs_maquina': 0})
    row, = orders.get_machinery_dashboard(category_id=category.id)['recent']
    assert row['cost_per_hour'] is None and row['liters_per_hour'] is None



@tagged('post_install', '-at_install')
class TestMachineryDashboard(TransactionCase):
    def test_native_dashboard_filters_and_costs(self):
        verify_dashboard(self.env)
