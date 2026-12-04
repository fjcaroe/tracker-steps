"""T101/T102 effective action, nested field and existing-record checks."""
import importlib
import ast
import json
from pathlib import Path
from lxml import etree


def check_fields(model, node):
    for child in node:
        if child.tag == 'field':
            field = env[model]._fields.get(child.get('name'))
            assert field, (model, child.get('name'))
            if field.relational:
                for view in child:
                    if view.tag in ('form', 'list', 'kanban'):
                        check_fields(field.comodel_name, view)
        elif child.tag != 'templates':
            check_fields(model, child)


def check_harvest_report():
    registry = env['step.cosecha.registry']
    version = tuple(map(int, EXPECTED.get('step_cosecha_operations', '0').split('.')))
    target_cerro = env.cr.dbname == 'CERRO_EL_PLOMO' or env.cr.dbname.startswith('MANAGEMENT_QA_CERRO_')
    reported = registry.search([('name', '=', 'OC00005-25-nov')]) if target_cerro and version >= (18, 0, 1, 3, 8) else registry.browse()
    if target_cerro and version >= (18, 0, 1, 3, 8):
        assert len(reported) == 1 and reported.state in ('costo', 'cont')
    candidate = reported or registry.search([('harvest_actual_kilos', '>', 0), ('company_id', '!=', False)], limit=1)
    company = candidate.company_id or env.company
    users = env['res.users'].search([
        ('id', '!=', 1), ('active', '=', True), ('share', '=', False),
        ('company_ids', 'in', company.ids),
    ], order='id')
    user = users.filtered(lambda row: row.id == 6) or users[:1]
    assert user, 'No existing harvest report review profile'
    report = env['step.harvest.report'].with_user(user).with_context(allowed_company_ids=company.ids)
    visible = report.env['ir.ui.menu']._visible_menu_ids()
    namespace = 'step_cosecha_operations.'
    parent = env.ref(namespace + 'menu_harvest_reports')
    assert parent.id in visible and parent.parent_id == env.ref('step_cosecha.menu_step_cosecha_root')
    for name in ('report', 'charts', 'workers'):
        menu = env.ref(namespace + 'menu_harvest_' + name)
        assert menu.parent_id == parent and menu.id in visible
        action = menu.action
        assert action.res_model == report._name
        views = report.get_views(action._get_action_dict()['views'] + [(action.search_view_id.id, 'search')])
        assert 'form' in views['views'] and 'list' in views['views']
        if name != 'report':
            arch = etree.fromstring(views['views']['graph']['arch'])
            assert arch.get('js_class') == 'harvest_report_graph'
        metadata = views['models'][report._name]['fields']
        assert all(metadata[key]['store'] and metadata[key]['aggregator'] == 'sum'
                   for key in ('boxes', 'kilos', 'deal', 'company_cost', 'bonus', 'total_cost', 'hours', 'days'))
    if candidate:
        domain = [('registry_id', '=', candidate.id)]
        rows = report.search(domain)
        assert rows and rows.registry_id == candidate
        assert rows.web_read({'registry_id': {}, 'kilos': {}, 'boxes': {}, 'employee_id': {}})
        assert report.read_group(domain, ['kilos:sum'], ['operation_day:day'])
        assert report.read_group(domain, ['kilos:sum'], ['employee_id'])
    if version >= (18, 0, 1, 3, 4):
        harvest = report.env['step.cosecha.registry']
        pesos = harvest.get_dashboard_data(period='all')
        dollars = harvest.get_dashboard_data(period='all', currency='usd')
        assert dollars['currency_name'] == 'USD' and pesos['currency_name'] == company.currency_id.name
        for page in (pesos, dollars):
            assert page['kpis']['cost_per_kg'] == page['totals']['cost_per_kg']
            assert abs(page['totals']['kilos'] - page['kpis']['kilos']) < 0.001
        chart = 'step_cosecha_operations/static/src/js/dashboard.js'
        assets = env['ir.asset']._get_asset_paths('web.assets_backend', {})
        assert any(parts[0] == '/' + chart for parts in assets)
        template = etree.parse(str(Path(ROOT) / 'step_cosecha_operations/static/src/xml/dashboard.xml'))
        assert template.xpath("//select[@aria-label='Moneda de costos']")
        assert template.xpath("//tfoot//th[normalize-space()='Total del período']")
        assert template.xpath("//article/span[normalize-space()='Costo unitario kilo']")
        if version >= (18, 0, 1, 3, 8):
            labels = [node.text for node in template.xpath("//table/thead/tr/th")[-4:]]
            assert labels == ['Costo cosechero', 'Otros costos y gastos', 'Costo total', 'Costo kilo']
            for page, currency in ((pesos, company.currency_id), (dollars, env.ref('base.USD'))):
                for row in [*page['recent'], page['totals']]:
                    if row['total_cost'] is None:
                        assert row['harvesters_cost'] is None and row['other_cost'] is None
                    else:
                        assert currency.compare_amounts(row['harvesters_cost'] + row['other_cost'], row['total_cost']) == 0
            if reported:
                orders = harvest.search([('company_id', '=', company.id)], order='date desc, id desc')
                offset = orders.ids.index(reported.id) // 50 * 50
                tracked, = [row for row in harvest.get_dashboard_data(period='all', offset=offset)['recent']
                            if row['id'] == reported.id]
                assert tracked['other_cost'] > 0 and tracked['harvesters_cost'] > 0
                assert company.currency_id.compare_amounts(
                    tracked['other_cost'], reported.harvest_activity_cost + reported.harvest_machinery_cost
                    + getattr(reported, 'step_inventory_consumption_cost', 0),
                ) == 0
                assert abs(tracked['cost_per_kg'] - tracked['total_cost'] / tracked['kilos']) < 0.001
                print('T280_REPORTED_HARVEST_OK ' + json.dumps({key: tracked[key] for key in (
                    'name', 'harvesters_cost', 'other_cost', 'total_cost', 'cost_per_kg',
                )}))
        print('HARVEST_CURRENCY_DASHBOARD_OK ' + json.dumps({
            'orders': pesos['kpis']['records'], 'pesos': pesos['totals'], 'usd': dollars['totals'],
        }))
    return True


try:
    for name, version in EXPECTED.items():
        module = env['ir.module.module'].search([('name', '=', name)])
        assert module.state == 'installed' and module.latest_version == version
        assert Path(importlib.import_module('odoo.addons.' + name).__file__).resolve().parent == (Path(ROOT) / name).resolve()
    menu = env.ref('step_cosecha.menu_step_cosecha_proceso')
    assert menu.parent_id == env.ref('step_cosecha.menu_step_cosecha_recepcion')
    assert menu.action == env.ref('step_cosecha.action_step_cosecha_proceso')
    for key, model in [('fruit_class', 'step.management.fruit.class'),
                       ('tag_state', 'step.packing.tag.state'),
                       ('tag_type', 'step.packing.tag.type')]:
        item = env.ref('step_cosecha_operations.menu_' + key)
        assert item.active and item.parent_id == env.ref('step_cosecha.menu_step_cosecha_config')
        assert item.action.res_model == model
        for kind in ('list', 'form'):
            assert env[model].get_view(view_type=kind)['arch']
    for model, ref in [('hr.salary.custom', 'step_hr.view_hr_salary_custom_form'),
                       ('step.cosecha.registry', 'step_cosecha.view_step_cosecha_registry_form')]:
        arch = etree.fromstring(env[model].get_view(view_id=env.ref(ref).id, view_type='form')['arch'])
        check_fields(model, arch)
        if model == 'hr.salary.custom':
            header = arch.xpath("//sheet/group/group/field[@name='partner_id']")[0]
            assert header.get('invisible') == "group_type != 'contratista'"
            assert not arch.xpath("//field[@name='contract_line']/list/field[@name='partner_id']")
        else:
            # Read representative real records through the web client's serializer.
            records = env[model].search([('type_tarea', '=', 'contratista')], limit=5)
            records.web_read({'name': {}, 'partner_id': {'fields': {'display_name': {}}},
                              'salary_id_contrac': {'fields': {'display_name': {}}},
                              'registry_tarja_line': {'fields': {'employee_id': {'fields': {'display_name': {}}}}}})
    tariff_view = env.ref('step_cosecha_operations.harvest_pricelist_form')
    assert not tariff_view.inherit_id, 'Harvest uses its own versioned native form'
    tariff_arch = etree.fromstring(env['product.pricelist'].get_view(
        view_id=tariff_view.id, view_type='form')['arch'])
    check_fields('product.pricelist', tariff_arch)
    assert not tariff_arch.xpath(".//field[starts-with(@name, 'x_')]")
    for field in ('product_tmpl_id', 'uom_id'):
        assert tariff_arch.xpath("//field[@name='item_ids']/list/field[@name='%s']" % field)
        assert tariff_arch.xpath("//field[@name='item_ids']/form//field[@name='%s'][@required]" % field)
    assert 'root_plan_id.name' in tariff_arch.xpath("//field[@name='cost_ids']")[0].get('domain')
    for kind in ('propio', 'contratista'):
        action = env.ref('step_cosecha.step_pricelist_action_' + kind + '_cosecha')
        assert action._get_action_dict()['views'][0] == (False, 'list')
        assert (tariff_view.id, 'form') in action._get_action_dict()['views']
        rates = env['product.pricelist'].search([('cosecha', '=', True), ('group_type', '=', kind)], limit=5)
        rates.web_read({'name': {}, 'cost_ids': {'fields': {'display_name': {}}},
            'item_ids': {'fields': {'labor_id': {'fields': {'display_name': {}}},
                                   'uom_id': {'fields': {'display_name': {}}}, 'fixed_price': {}}}})
    if 'step_harvest_launcher' in EXPECTED:
        from odoo.addons.step_harvest_launcher.controllers.scope import environment_scope
        assert len(environment_scope(env)) == 64
        assert env.ref('step_harvest_launcher.menu_harvest_root').action == env.ref('step_harvest_launcher.action_open_harvest')
        assert env.ref('step_harvest_launcher.action_open_harvest').url == '/harvest/open'
    dashboard = 'harvest_hours_per_day' in env['res.company']._fields
    if dashboard:
        data = env['step.cosecha.registry'].get_dashboard_data()
        assert data['period'] == 'today' and 0 < data['hours_per_day'] <= 24
        assert all(key in data for key in ('species', 'farms', 'offset', 'limit', 'recent'))
        for row in data['recent']:
            assert all(key in row for key in ('workers', 'hours', 'average_kg', 'total_cost', 'cost_per_kg', 'species'))
        harvest = env['step.cosecha.registry']
        if 'harvest_actual_kilos' in harvest._fields:
            home = env.ref('step_cosecha.menu_step_cosecha_dashboard')
            assert home.active and home.action.tag == 'step_cosecha.dashboard'
            for kind in ('form', 'list'):
                view = env.ref('step_cosecha.view_step_cosecha_registry_' + kind)
                arch = etree.fromstring(harvest.get_view(view_id=view.id, view_type=kind)['arch'])
                assert arch.xpath(".//field[@name='harvest_actual_kilos']")
            weights = harvest.get_dashboard_data(period='all')
            if weights['kpis']['records'] <= weights['limit']:
                assert abs(weights['kpis']['kilos'] - sum(
                    row['kilos'] for row in weights['recent']
                )) < 0.001
        settings = env.ref('step_cosecha_operations.harvest_dashboard_settings')
        arch = etree.fromstring(env['res.config.settings'].get_view(view_id=settings.id, view_type='form')['arch'])
        assert arch.xpath(".//field[@name='harvest_hours_per_day']")
        assert env.ref('step_cosecha_operations.menu_harvest_dashboard_settings').action
    costing = 'harvest_unit_price' in env['step.cosecha.registry.line']._fields
    if costing:
        arch = etree.fromstring(env['step.cosecha.registry'].get_view(
            view_id=env.ref('step_cosecha.view_step_cosecha_registry_form').id, view_type='form')['arch'])
        assert arch.xpath("//header/button[@name='action_return_approved']")
        if 'harvest_bonus' in env['step.cosecha.tarja.line']._fields:
            for name in ('harvest_worker_nip', 'harvest_bonus', 'harvest_total_cost'):
                assert arch.xpath("//page[@name='movi_cost_line']//field[@name='%s']" % name)
            for name in ('menu_step_cosecha_registry', 'menu_acount_cosecha_contra'):
                entry = env.ref('step_cosecha.' + name)
                assert entry.active and entry.action
        for name in ('harvest_min_quantity', 'harvest_unit_price', 'harvest_salary_base'):
            assert arch.xpath("//page[@name='movi_line']//field[@name='%s']" % name)
        for kind in ('pro', 'contratista'):
            action = env.ref('step_cosecha.action_step_cosecha_costo_pro' if kind == 'pro'
                else 'step_cosecha.action_step_cosecha_registry_costo')
            assert action.res_model == 'step.cosecha.registry'
        if 'harvest_cost_usd' in env['step.cosecha.registry']._fields:
            harvest = env['step.cosecha.registry']
            assert arch.xpath("//page[@name='harvest_usd']//field[@name='harvest_cost_usd']")
            analysis = env.ref('step_cosecha.menu_analysis_step_cosecha')
            assert analysis.active and analysis.action.res_model == harvest._name
            views = harvest.get_views([
                (False, 'graph'), (False, 'pivot'), (analysis.action.search_view_id.id, 'search'),
            ])
            measure = views['models'][harvest._name]['fields']['harvest_cost_usd']
            assert measure['store'] and measure['aggregator'] == 'sum'
            assert harvest._read_group([], [], ['harvest_cost_usd:sum'])
        existing = env['step.cosecha.registry'].search([('company_id', '=', env.company.id)], limit=8)
        existing.web_read({'name': {}, 'state': {}, 'registry_line': {'fields': {
            'harvest_min_quantity': {}, 'harvest_unit_price': {}, 'harvest_salary_base': {},
            'total_trato': {}, 'variable_trato': {}, 'cost_empresa': {}}}})
    report_verified = 'step.harvest.report' in env and check_harvest_report()
    if 'step_activities_company' in EXPECTED:
        tariffs = env['step.tarja']
        order_field = tariffs._fields['step_harvest_registry_id']
        assert order_field.comodel_name == 'step.cosecha.registry' and order_field.check_company
        for menu_name in ('menu_step_tarja', 'menu_step_tarja_contra'):
            action = env.ref('step_hr.' + menu_name).action
            assert action.res_model == tariffs._name
            form_id = dict((kind, view) for view, kind in action.views)['form']
            arch = etree.fromstring(tariffs.get_view(view_id=form_id, view_type='form')['arch'])
            assert arch.xpath("//field[@name='step_is_harvest_activity']")
            order, = arch.xpath("//field[@name='step_harvest_registry_id']")
            assert order.get('required') == 'step_is_harvest_activity'
            assert order.get('domain') == "[('company_id', '=', company_id)]"
            centers = arch.xpath("//list/field[@name='cost_id']")
            assert len(centers) == 3 and all('step_tariff_cost_center_ids' in node.get('domain') for node in centers)
        harvest_form = env.ref('step_cosecha.view_step_cosecha_registry_form')
        arch = etree.fromstring(env[harvest_form.model].get_view(view_id=harvest_form.id, view_type='form')['arch'])
        assert arch.xpath("//page[@name='harvest_usd']//field[@name='harvest_activity_cost']")
        print('MANAGEMENT_REGISTRY_OK ' + json.dumps({
            'ticket': 274, 'own_and_contractor_forms': True, 'center_fallback': True, 'harvest_cost': True}))
    if tuple(map(int, EXPECTED.get('step_cosecha_operations', '0').split('.'))) >= (18, 0, 1, 3, 6):
        usage = env['step.hrs.machinery']
        field = usage._fields['step_harvest_registry_id']
        assert field.comodel_name == 'step.cosecha.registry' and field.check_company
        menu = env.ref('step_machinery.menu_step_hrs_machinery')
        assert menu.active and menu.action.res_model == usage._name
        forms = dict((kind, view_id) for view_id, kind in menu.action.views)
        company = env.company
        if env.cr.dbname == 'QA-CERROELPLOMO' or env.cr.dbname.startswith('MANAGEMENT_QA_QA-CERRO_'):
            example = usage.search([('ot_number', '=', '1'), ('date', '=', '2026-11-25'), ('company_id', '=', 1)])
            assert len(example) == 1
            company = example.company_id
        else:
            example = usage.search([('company_id', '=', company.id), ('state', 'in', ('costed', 'accounted'))], limit=1)
        users = env['res.users'].search([('share', '=', False), ('id', '!=', 1), ('company_ids', 'in', company.ids)])
        user = users.filtered(lambda row: row.id == 6) or users[:1]
        assert user
        scoped = usage.with_user(user).with_context(allowed_company_ids=company.ids)
        assert menu.id in scoped.env['ir.ui.menu']._visible_menu_ids()
        machinery = etree.fromstring(scoped.get_view(forms['form'], 'form')['arch'])
        assert machinery.xpath("//field[@name='step_harvest_registry_id']")
        assert machinery.xpath("//page[@name='machinery_usd_cost']//field[@name='machinery_cost_usd']")
        harvest = env['step.cosecha.registry']
        form = env.ref('step_cosecha.view_step_cosecha_registry_form')
        assert etree.fromstring(harvest.get_view(form.id, 'form')['arch']).xpath(
            "//page[@name='harvest_usd']//field[@name='harvest_machinery_cost']")
        data = scoped.browse(example.ids).web_read({
            name: {} for name in ('date', 'total_cost', 'machinery_usd_rate_date', 'machinery_usd_rate', 'machinery_cost_usd')
        })
        print('MANAGEMENT_REGISTRY_OK ' + json.dumps({'ticket': 278, 'machinery_form': True, 'case': data}, default=str))
    if 'step_machinery_order_costs' in EXPECTED:
        form = env['step.hrs.machinery'].get_view(
            view_id=env.ref('step_machinery.view_step_hrs_machinery_form').id, view_type='form',
        )
        form_arch = etree.fromstring(form['arch'])
        for field, target in (
            ('step_activity_order_id', 'step.tarja'),
            ('step_machinery_order_id', 'step.hrs.machinery'),
            ('step_packing_order_id', 'step.packing.production'),
        ):
            assert form_arch.xpath(f".//field[@name='{field}']"), field
            assert env['step.hrs.machinery']._fields[field].comodel_name == target
        for model, view_id in (
            ('step.tarja', 'step_hr.view_step_tarja_form'),
            ('step.packing.production', 'step_packing_operations.view_packing_production_form'),
            ('step.agriculture.application', 'step_agriculture_records.view_application_form'),
        ):
            view = env[model].get_view(view_id=env.ref(view_id).id, view_type='form')
            assert etree.fromstring(view['arch']).xpath(".//field[@name='step_received_machinery_cost']"), model
    if 'step_order_inventory_costs' in EXPECTED:
        picking = env['stock.picking']
        architecture = etree.fromstring(picking.get_view(
            view_id=env.ref('stock.view_picking_form').id, view_type='form',
        )['arch'])
        for field in ('bpa', 'activity', 'machinery', 'harvest'):
            assert architecture.xpath(f".//field[@name='step_consumption_{field}_id']"), field
        assert architecture.xpath(".//field[@name='analytic_distribution'][@widget='analytic_distribution']")
        types = env['stock.picking.type']
        for bpa in types.search([('sequence_code', '=', 'BPACONS'), ('code', '=', 'internal')]):
            for codes in (['CON-AGR'], ['CON-MQ', 'MQCONS'], ['CON-COS']):
                operation = types.search([('company_id', '=', bpa.company_id.id),
                    ('sequence_code', 'in', codes), ('code', '=', 'internal')])
                assert len(operation) == 1 and operation.default_location_dest_id.usage == 'production', codes
                assert operation.default_location_src_id.usage == 'internal', codes
        stock_menu = env.ref('stock.menu_stock_root')
        assert stock_menu.active and stock_menu.id in env['ir.ui.menu']._visible_menu_ids()
        if 'inventory_picking_id' in env['step.hrs.machinery']._fields:
            legacy = picking.search([('name', '=', 'MQ-CONS/00003'), ('state', '=', 'done')])
            if legacy:
                orders = env['step.hrs.machinery'].search([('inventory_picking_id', 'in', legacy.ids)])
                assert orders, 'Keep the original machinery transfer relation'
                for order in orders:
                    expected = -sum(order.inventory_picking_id.move_ids.stock_valuation_layer_ids.mapped('value'))
                    assert expected and order.step_inventory_consumption_cost == expected
                print('MANAGEMENT_REGISTRY_OK ' + json.dumps({'ticket': 279,
                    'existing_machinery_consumption': legacy.mapped('name'),
                    'costs': orders.mapped('step_inventory_consumption_cost')}))
    lifecycle = 'mobile_state_date' in env['step.cosecha.registry']._fields
    crew_attendance = 'harvest_crew_id' in env['hr.attendance']._fields if 'hr.attendance' in env else False
    if lifecycle:
        arch = etree.fromstring(env['step.cosecha.registry'].get_view(
            view_id=env.ref('step_cosecha.view_step_cosecha_registry_form').id, view_type='form')['arch'])
        for field in ('mobile_status', 'mobile_state_date', 'mobile_state_user_id'):
            assert arch.xpath(".//field[@name='%s']" % field), field
        if tuple(map(int, EXPECTED.get('step_harvest_launcher', '0').split('.'))) >= (18, 0, 1, 4, 1):
            for field in ('mobile_approver_id', 'mobile_approved_by_id', 'mobile_approved_at'):
                assert arch.xpath(".//field[@name='%s']" % field), field
    if crew_attendance:
        cosecha_scope = tuple(map(int, EXPECTED.get('step_harvest_launcher', '0').split('.'))) >= (18, 0, 1, 4, 1)
        for kind, parent in (('own', 'menu_step_cosecha_main'), ('contractor', 'menu_step_cosecha_main_contra')):
            menu = env.ref('step_harvest_launcher.menu_harvest_attendance_' + kind)
            assert menu.active and menu.parent_id == env.ref('step_cosecha.' + parent)
            assert menu.action == env.ref('step_harvest_launcher.harvest_attendance_' + kind)
            assert menu.action.res_model == 'hr.attendance'
            if cosecha_scope:
                assert ast.literal_eval(menu.action.context)['harvest_attendance_scope'] == 'cosecha'
            assert menu.action._get_action_dict()['views'][0] == (
                env.ref('step_harvest_launcher.harvest_attendance_list').id, 'list')
        for kind in ('list', 'form'):
            view = env.ref('step_harvest_launcher.harvest_attendance_' + kind)
            arch = etree.fromstring(env['hr.attendance'].get_view(view_id=view.id, view_type=kind)['arch'])
            check_fields('hr.attendance', arch)
            for field in ('employee_id', 'harvest_crew_id', 'check_in', 'check_out', 'worked_hours'):
                assert arch.xpath(".//field[@name='%s']" % field), field
        attendance = env['hr.attendance'].with_context(harvest_attendance_scope='cosecha') if cosecha_scope else env['hr.attendance']
        attendance.search([('harvest_crew_id.company_id', '=', env.company.id)], limit=8).web_read({
            'employee_id': {'fields': {'display_name': {}}}, 'harvest_crew_id': {'fields': {'display_name': {}}},
            'check_in': {}, 'check_out': {}, 'worked_hours': {}})
    print('MANAGEMENT_REGISTRY_OK ' + json.dumps({'tickets': [101, 102, 231, *([232] if 'step_harvest_launcher' in EXPECTED else []), *([234] if dashboard else []), *([235] if costing else []), *([236] if lifecycle else []), *([237] if crew_attendance else [])], 'versions': EXPECTED,
          'native_masters': True, 'contractor_header': True, 'nested_fields_valid': True,
          'existing_records_web_read': True, 'harvest_tariff_menu_form': True,
          'harvest_tariff_native_labor_unit': True, 'harvest_tariff_center_scope': True,
          'harvest_own_form_without_studio': True,
          'harvest_api_context_scope': 'step_harvest_launcher' in EXPECTED,
          'harvest_dashboard_native_filters_table_settings': dashboard,
          'harvest_costing_native_rate_and_return': costing,
          'harvest_pivot_graph_report_flow': report_verified,
          'harvest_mobile_lifecycle_form': lifecycle,
          'harvest_crew_attendance_menu_form': crew_attendance}))
finally:
    env.cr.rollback()
