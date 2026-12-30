"""T272: native panel, permissions, real company data and drill-down consistency."""
import importlib
import json
from pathlib import Path
from lxml import etree
from native_business_profile import scoped_business_environment

try:
    for name, version in EXPECTED.items():
        module = env['ir.module.module'].search([('name','=',name)])
        assert module.state == 'installed' and module.latest_version == version
        assert Path(importlib.import_module('odoo.addons.'+name).__file__).resolve().parent == Path(ROOT)/name
    scoped = scoped_business_environment(env)
    menu = scoped.ref('step_packing_operations.menu_packing_operations_dashboard')
    assert menu.id in scoped['ir.ui.menu']._visible_menu_ids()
    assert menu.action.tag == 'step_packing_operations.dashboard'
    for model in ('step.packing.production','stock.quant.package'):
        form = scoped[model].get_view(view_type='form')
        assert etree.fromstring(form['arch']).tag == 'form'
    result = scoped['step.packing.order'].get_dashboard_data('month')
    assert result['company_name'] == scoped.company.display_name
    assert len(result['actions']) == 9
    packing_orders = scoped['step.packing.production'].search(result['actions']['packing_export_kg']['domain'])
    packing_ids = set(packing_orders.step_packing_output_tag_ids.filtered(
        lambda t: t.step_packing_result == 'export').ids)
    received_ids = set(result['actions']['received_export_kg']['domain'][0][2])
    assert packing_ids.isdisjoint(received_ids)
    for row in result['recent_productions']:
        production = scoped['step.packing.production'].browse(row['id'])
        assert row['variety'] == (production.fruit_variety_id.display_name or '')
        assert row['export_percent'] == (row['export_kg'] / row['input_kg'] * 100 if row['input_kg'] > 0 else None)
    order_fields = {'processed_kg': 'step_packing_input_kg',
                    'packing_export_kg': 'step_packing_export_kg'}
    for key, action in result['actions'].items():
        records = scoped[action['res_model']].search(action['domain'])
        assert all(not row.company_id or row.company_id == scoped.company for row in records)
        expected = len(records) if key == 'open_productions' else sum(records.mapped(order_fields.get(key, 'step_actual_kg')))
        assert abs(result['kpis'][key] - expected) < 0.000001
    branches = env['res.company'].search([('id', 'child_of', scoped.company.id)])
    active_branches = env['stock.quant.package'].search([
        ('is_fruit_tag', '=', True), ('company_id', 'in', branches.ids)]).company_id
    branch_results = []
    for company in active_branches:
        branch = scoped_business_environment(env, company=company)
        data = branch['step.packing.order'].get_dashboard_data(
            period='custom', date_from='2000-01-01', date_to='2099-12-31')
        for key, action in data['actions'].items():
            records = branch[action['res_model']].search(action['domain'])
            assert all(not record.company_id or record.company_id == company for record in records)
            expected = len(records) if key == 'open_productions' else sum(records.mapped(order_fields.get(key, 'step_actual_kg')))
            assert abs(data['kpis'][key] - expected) < 0.000001
        # Validate the historical E receipts affected by completed conversions
        # against the real dashboard actions, including the aggregate export KPI.
        if 'step_packed_conversion_of_id' in branch['stock.picking']._fields:
            conversions = branch['stock.picking'].search([
                ('company_id', '=', company.id), ('state', '=', 'done'),
                ('step_fruit_reception_kind', '=', 'process'),
                ('step_packed_conversion_of_id', '!=', False),
            ])
            converted_source_ids = set()
            for conversion in conversions:
                origin = conversion.step_packed_conversion_of_id
                if origin.company_id == company and origin.state == 'done' and origin.step_fruit_reception_kind == 'packed':
                    tags = conversion.fruit_tag_line_ids.package_id.filtered(lambda tag: tag.step_tag_kind == 'C')
                    sources = tags.step_tag_line_ids.source_package_id & origin.fruit_tag_line_ids.package_id
                    converted_source_ids.update(sources.ids)
            for key in ('received_export_kg', 'export_kg'):
                assert converted_source_ids.isdisjoint(data['actions'][key]['domain'][0][2]), key
            print('T393_DASHBOARD_CONVERSIONS_OK '+json.dumps({
                'company': company.id, 'receipts': len(conversions), 'source_tags': len(converted_source_ids)}))
        branch_results.append({'company': company.id, 'kpis': data['kpis']})
    t389 = None
    if 'cerro' in env.cr.dbname.lower():
        company = env['res.company'].browse(41).exists()
        if company:
            branch = scoped_business_environment(env, company=company)
            data = branch['step.packing.order'].get_dashboard_data(
                period='custom', date_from='2026-09-01', date_to='2027-08-31')
            orders = branch['step.packing.production'].search([
                ('company_id', '=', company.id), ('date', '>=', '2026-09-01'),
                ('date', '<=', '2027-08-31'), ('state', 'in', ['closed','costed','accounted'])])
            for key, field in order_fields.items():
                assert abs(data['kpis'][key] - sum(orders.mapped(field))) < 0.000001
                assert set(data['actions'][key]['domain'][0][2]) == set(orders.ids)
            t389 = {'company': company.id, 'processed_kg': data['kpis']['processed_kg'],
                    'packing_export_kg': data['kpis']['packing_export_kg'], 'orders': len(orders)}
    assets = env['ir.asset']._get_asset_paths('web.assets_backend', {})
    assert any('step_packing_dashboard/static/src/dashboard.js' in str(asset) for asset in assets)
    print('MANAGEMENT_REGISTRY_OK '+json.dumps({'ticket':272,'versions':EXPECTED,'native_menu_and_forms':True,
        'existing_profile':scoped.uid,'company':scoped.company.id,'drilldowns':True,
        'filters':result['filters'],'kpis':result['kpis'],'branches':branch_results,'t389':t389,'writes':False},default=str))
finally:
    env.cr.rollback()
