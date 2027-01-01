"""Check the native weekly task form and report in an isolated registry."""
import importlib
from lxml import etree


for name, version in EXPECTED.items():
    module = env['ir.module.module'].search([('name', '=', name)])
    assert module.state == 'installed' and module.latest_version == version, name
    assert importlib.import_module('odoo.addons.' + name).__file__.startswith(ROOT + '/'), name

plan = env['step.management.plan']
line = env['step.management.plan.line']
for name, model in (
    ('activity_id', 'account.analytic.account'), ('product_id', 'product.product'),
    ('season_id', 'step.temporada'), ('species_id', 'step.especie'), ('variety_id', 'step.variedad'),
):
    assert line._fields[name].comodel_name == model and line._fields[name].store, name
form_id = env.ref('step_management_costs.view_management_plan_form').id
form = etree.fromstring(plan.get_view(view_id=form_id, view_type='form')['arch'])
columns = form.xpath('//field[@name="line_ids"]/list/field')
column_names = [column.get('name') for column in columns]
assert column_names[column_names.index('center_id') + 1:column_names.index('center_id') + 3] == ['activity_id', 'product_id']
assert column_names[column_names.index('uom_id') + 1] == 'amount_clp'
action = env.ref('step_management_costs.action_management_weekly_task_report')
menu = env.ref('step_management_costs.menu_weekly_task_report')
assert menu.action == action and action.res_model == line._name
search = etree.fromstring(line.get_view(view_id=action.search_view_id.id, view_type='search')['arch'])
for name in ('activity_id', 'product_id', 'season_id', 'species_id', 'variety_id', 'uom_id'):
    assert search.xpath(f'//field[@name="{name}"]'), name
pivot_id = env.ref('step_management_costs.view_management_weekly_task_report_pivot').id
pivot = etree.fromstring(line.get_view(view_id=pivot_id, view_type='pivot')['arch'])
for name in ('amount_clp', 'amount_usd', 'quantity'):
    assert pivot.xpath(f'//field[@name="{name}"][@type="measure"]'), name
print('MANAGEMENT_REGISTRY_OK WEEKLY_PLANNING')
