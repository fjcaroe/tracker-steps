import importlib
import json
from pathlib import Path

from lxml import etree
from odoo.tools.float_utils import float_compare

from native_business_profile import scoped_business_environment


try:
    if 'step_packing_interplant' in EXPECTED:
        exec(compile((Path(PROBE_TOOLS) / 'verify_interplant_dispatch.py').read_text(), 'verify_interplant_dispatch.py', 'exec'))
    if 'step_producer_fruit_reports' in EXPECTED:
        source = Path(PROBE_TOOLS) / 'verify_process_report_date.py'
        exec(compile(source.read_text(), str(source), 'exec'))
    name = 'step_packing_ticket_revision'
    version = EXPECTED[name]
    module = env['ir.module.module'].search([('name', '=', name), ('state', '=', 'installed')])
    assert module.latest_version == version
    assert Path(importlib.import_module('odoo.addons.' + name).__file__).resolve().parent == Path(ROOT) / name
    scoped = scoped_business_environment(env)
    installed_version = tuple(map(int, version.split('.')))
    if installed_version >= (18, 0, 1, 2, 21):
        history_menu = scoped.ref('step_packing_ticket_revision.fruit_stock_history_menu')
        assert history_menu.id in scoped['ir.ui.menu']._visible_menu_ids()
        history_action = history_menu.action
        package = scoped['stock.quant.package']
        list_arch = etree.fromstring(package.get_view(
            view_id=history_action.view_id.id, view_type='list')['arch'])
        columns = list_arch.xpath('/list/field/@name')
        initial = columns.index('step_stock_original_qty')
        assert columns[initial:initial + 5] == [
            'step_stock_original_qty', 'step_stock_processed_qty', 'step_stock_repacked_qty',
            'step_stock_dispatched_qty', 'step_stock_available_qty',
        ]
        form = etree.fromstring(package.get_view(view_type='form')['arch'])
        assert form.xpath("//field[@name='step_stock_processed_tag_ids']/list/field[@name='step_stock_process_ot_id']")
        assert form.xpath("//field[@name='step_stock_processed_tag_ids']/list/field[@name='step_actual_boxes']")
        assert form.xpath("//field[@name='step_stock_processed_tag_ids']/list/field[@name='step_actual_kg']")
        from odoo.tools.safe_eval import safe_eval
        history_domain = safe_eval(history_action.domain, {'allowed_company_ids': scoped.companies.ids})
        records = package.search(history_domain, limit=30)
        divided = package.search(history_domain + [('step_stock_split_child_ids','!=',False)], limit=15)
        for tag in records | divided:
            assert not tag.step_stock_split_parent_id
            assert not float_compare(tag.step_stock_original_qty,
                tag.step_stock_processed_qty + tag.step_stock_repacked_qty +
                tag.step_stock_dispatched_qty + tag.step_stock_available_qty, precision_digits=2)
        print('T397_FRUIT_STOCK_OK ' + json.dumps({'menu': True, 'form': True,
              'rows_checked': len(records), 'divisions_checked': len(divided)}))
    if 'step_export' in EXPECTED:
        export = env['ir.module.module'].search([('name', '=', 'step_export'), ('state', '=', 'installed')])
        assert export.latest_version == EXPECTED['step_export']
        assert Path(importlib.import_module('odoo.addons.step_export').__file__).resolve().parent == Path(ROOT) / 'step_export'
        action = env.ref('step_export.action_export_receiver_settlement')
        menu = env['ir.ui.menu'].search([('action', '=', f'ir.actions.act_window,{action.id}')], limit=1)
        assert menu
        view = env.ref('step_export.view_export_receiver_settlement_form')
        form = etree.fromstring(env[action.res_model].get_view(view_id=view.id, view_type='form')['arch'])
        assert form.xpath("//button[@name='action_prepare_grade_lines']")
        assert form.xpath("//field[@name='grade_line_ids']/list/field[@name='caliber_id']")
        print('T268_SETTLEMENT_REGISTRY_OK ' + json.dumps({'version': export.latest_version,
              'menu': True, 'native_grade_form': True}))
    if installed_version >= (18, 0, 1, 2, 9):
        packed_menu = scoped.ref('step_inventory_packing.menu_steps_fruit_packed_reception')
        assert packed_menu.id in scoped['ir.ui.menu']._visible_menu_ids()
        packed_action = packed_menu.action
        packed_views = {kind: view for view, kind in packed_action.views}
        model = scoped['stock.picking']
        packed_list = etree.fromstring(model.get_view(view_id=packed_views['list'], view_type='list')['arch'])
        importer = scoped.ref('step_packing_ticket_revision.action_external_packed_reception_import')
        assert packed_list.xpath("//header/button[@name=$action]", action=str(importer.id))
        packed_form = etree.fromstring(model.get_view(view_id=packed_views['form'] or None, view_type='form')['arch'])
        assert packed_form.xpath("//field[@name='step_external_reception_folio']")
        assert packed_form.xpath("//field[@name='fruit_tag_line_ids']/list/field[@name='box_count']")
        print('MANAGEMENT_REGISTRY_OK ' + json.dumps({'ticket': 255, 'version': version,
              'packed_reception_menu': True, 'xlsx_wizard_and_native_form': True}))
    if installed_version >= (18, 0, 1, 2, 7):
        materials = scoped.ref('step_packing_ticket_revision.menu_packaging_materials')
        assert materials.parent_id == scoped.ref('step_packing_operations.menu_packing_operations_masters')
        assert materials.id in scoped['ir.ui.menu']._visible_menu_ids()
        action = materials.action.run()
        products = scoped[action['res_model']]
        root = scoped['product.category'].browse(action['context']['default_categ_id'])
        assert root and action['domain'] == [('categ_id', 'child_of', root.id)]
        assert action['views'] == [(scoped.ref('product.product_template_tree_view').id, 'list'), (False, 'form')]
        assert etree.fromstring(products.get_view(view_id=action['views'][0][0], view_type='list')['arch']).tag == 'list'
        assert etree.fromstring(products.get_view(view_type='form')['arch']).xpath("//field[@name='categ_id']")
        found = products.search(action['domain'])
        assert found and all(category.parent_path.startswith(root.parent_path) for category in found.categ_id)
        other = products.search(['!', ('categ_id', 'child_of', root.id)], limit=1)
        if other:
            assert not products.search(action['domain'] + [('id', '=', other.id)])
        print('MANAGEMENT_REGISTRY_OK ' + json.dumps({'ticket': 218, 'version': version,
              'materials_menu': True, 'native_product_form': True, 'materials': len(found)}))
    menu = scoped.ref('step_packing_ticket_revision.menu_external_fruit_reception_import')
    assert menu.id in scoped['ir.ui.menu']._visible_menu_ids()
    wizard = scoped[menu.action.res_model]
    assert wizard.check_access_rights('create', raise_exception=False)
    arch = etree.fromstring(wizard.get_view(view_id=menu.action.view_id.id, view_type='form')['arch'])
    assert arch.xpath("//button[@name='action_import']") and arch.xpath("//field[@name='file']")
    reception = scoped.ref('step_inventory_packing.action_steps_fruit_process_reception')
    views = dict((kind, ref) for ref, kind in reception.views)
    if installed_version >= (18, 0, 1, 2, 0):
        assert arch.xpath("//field[@name='template_id']") and arch.xpath("//button[@name='action_review']")
        list_view = etree.fromstring(scoped['stock.picking'].get_view(view_id=views['list'], view_type='list')['arch'])
        assert list_view.get('import') == '0'
        assert list_view.xpath("//header/button[@name='%s']" % menu.action.id)
    if installed_version >= (18, 0, 1, 2, 1):
        list_menu = scoped.ref('step_inventory_packing.menu_steps_fruit_process_reception')
        assert list_menu.action == reception and list_menu.id in scoped['ir.ui.menu']._visible_menu_ids()
        columns = ('step_reception_product_ids', 'step_reception_packaging_ids', 'step_reception_container_qty',
                   'step_reception_net_kg', 'step_reception_avg_kg')
        for name in columns:
            field, = list_view.xpath("/list/field[@name=$name]", name=name)
            assert field.get('optional') == 'show'
            if name in ('step_reception_container_qty', 'step_reception_net_kg'):
                assert field.get('sum')
        pickings = scoped['stock.picking'].search([
            ('step_fruit_reception_kind', '=', 'process'), ('state', '=', 'done'),
            ('fruit_tag_line_ids', '!=', False),
        ], limit=12)
        precision = scoped['decimal.precision'].precision_get('Stock Weight')
        container_precision = scoped['decimal.precision'].precision_get('Product Unit of Measure')
        for picking in pickings:
            lines = picking.fruit_tag_line_ids
            containers, kilos = sum(lines.mapped('quantity')), sum(lines.mapped('kilos'))
            if containers and kilos:
                assert float_compare(picking.step_reception_container_qty, containers,
                                     precision_digits=container_precision) == 0
                assert float_compare(picking.step_reception_net_kg, kilos, precision_digits=precision) == 0
                assert float_compare(picking.step_reception_avg_kg, kilos / containers,
                                     precision_digits=precision) == 0
        print('MANAGEMENT_REGISTRY_OK ' + json.dumps({'ticket': 197, 'version': version,
              'process_reception_menu': True, 'list_columns_and_sums': True, 'existing_receipts_read': len(pickings)}))
    view = views['form']
    arch = etree.fromstring(scoped['stock.picking'].get_view(view_id=view, view_type='form')['arch'])
    assert arch.xpath("//field[@name='step_external_reception_folio']")
    assert arch.xpath("//field[@name='fruit_tag_line_ids']/list/field[@name='step_fruit_palletized']")
    if 'step_packing_reception_revision' in EXPECTED and installed_version >= (18, 0, 1, 2, 4):
        assert arch.xpath("//button[@name='action_step_reverse_fruit_receipt']")
        assert arch.xpath("//field[@name='step_fruit_correction_of_id']")
        folio_index = ('step_external_active_reception_folio_farm' if installed_version >= (18, 0, 1, 2, 6)
                       else 'step_external_active_reception_folio')
        env.cr.execute("SELECT to_regclass(%s)", [folio_index])
        assert env.cr.fetchone()[0]
        dispatch_menu = scoped.ref('step_dispatch_guide.menu_dispatch_types')
        assert dispatch_menu.id in scoped['ir.ui.menu']._visible_menu_ids()
        types = scoped[dispatch_menu.action.res_model]
        dispatch_arch = etree.fromstring(types.get_view(view_type='form')['arch'])
        assert dispatch_arch.xpath("//field[@name='company_ids']")
        guide = scoped.ref('step_dispatch_guide.view_dispatch_guide_form')
        guide_arch = etree.fromstring(scoped[guide.model].get_view(view_id=guide.id, view_type='form')['arch'])
        assert guide_arch.xpath("//field[@name='dispatch_type_id' and contains(@domain, 'company_ids')]")
        print('MANAGEMENT_REGISTRY_OK ' + json.dumps({'tickets': [204, 205, 206],
              'dispatch_types': True, 'active_folio': True, 'reversal': True}))
    if installed_version >= (18, 0, 1, 2, 6):
        assert 'cada combinación de referencia y fundo' in wizard.with_context(lang='es_CL').get_view(
            view_id=menu.action.view_id.id, view_type='form')['arch']
        env.cr.execute("SELECT to_regclass('step_external_active_reception_folio_farm'), "
                       "to_regclass('step_external_active_reception_folio')")
        current_index, previous_index = env.cr.fetchone()
        assert current_index and not previous_index
        print('T214_REGISTRY_OK ' + json.dumps({'import_menu': True, 'wizard': True, 'unique_per_farm': True}))
    if installed_version >= (18, 0, 1, 2, 0):
        process_menu = scoped.ref('step_packing_ticket_revision.menu_external_packing_process_import')
        assert process_menu.id in scoped['ir.ui.menu']._visible_menu_ids()
        process = scoped[process_menu.action.res_model]
        arch = etree.fromstring(process.get_view(view_id=process_menu.action.view_id.id, view_type='form')['arch'])
        assert arch.xpath("//field[@name='mapping_ids']") and arch.xpath("//button[@name='action_import']")
        assert arch.xpath("//field[@name='file']") and arch.xpath("//button[@name='action_review']")
        ot = scoped['step.packing.production']
        ot_view = scoped.ref('step_packing_operations.view_packing_production_form')
        ot_arch = etree.fromstring(ot.get_view(view_id=ot_view.id, view_type='form')['arch'])
        assert ot_arch.xpath("//field[@name='step_external_process_folio']")
        if installed_version >= (18, 0, 1, 2, 2):
            assert arch.xpath("//field[@name='commercial_product_id']")
            assert ot_arch.xpath("//field[@name='step_packing_overweight_kg']")
        if installed_version >= (18, 0, 1, 2, 3):
            assert arch.xpath("//field[@name='pallet_type_id']")
            assert ot_arch.xpath("//page[@name='external_partial_inputs']/field[@name='step_external_input_ids']")
            package = scoped.ref('step_inventory_packing.view_quant_package_form_steps_fruit')
            package_arch = etree.fromstring(scoped[package.model].get_view(view_id=package.id, view_type='form')['arch'])
            assert package_arch.xpath("//field[@name='step_external_completion_source_ids']")
            assert package_arch.xpath("//field[@name='step_external_source_variety_id']")
            if installed_version >= (18, 0, 1, 2, 15):
                assert package_arch.xpath("//field[@name='step_external_source_caliber_id']")
        if installed_version >= (18, 0, 1, 2, 13):
            assert ot_arch.xpath("//field[@name='step_packing_output_tag_ids']/list/field[@name='step_external_pallet_folio']")
            assert package_arch.xpath("//field[@name='step_external_pallet_gross_kg']")
        if installed_version >= (18, 0, 1, 2, 14):
            assert ot_arch.xpath("//field[@name='step_external_waste_ids']/list/field[@name='net_kg']")
            assert not arch.xpath("//field[@name='waste_product_id']")
        if installed_version >= (18, 0, 1, 2, 18):
            assert arch.xpath("//field[@name='accept_mixed_varieties']")
            assert arch.xpath("//div[contains(@class, 'alert-warning')]")
            assert package_arch.xpath("//field[@name='step_external_accepted_variety_ids']")
            assert package_arch.xpath("//field[@name='step_external_variety_ids']")
            print('T313_REGISTRY_OK ' + json.dumps({'version': version,
                  'packing_menu': True, 'confirmation': True, 'variety_trace': True}))
        elif installed_version == (18, 0, 1, 2, 13):
            assert arch.xpath("//field[@name='waste_product_id' and @required='has_waste']")
        if installed_version >= (18, 0, 1, 2, 20):
            assert arch.xpath("//field[@name='allow_mixed_raw_material']")
            assert ot_arch.xpath("//field[@name='step_mixed_raw_material']")
            for field in ('step_result_product_id', 'step_packaging_id'):
                assert ot_arch.xpath("//field[@name='step_packing_input_tag_ids']/list/field[@name=$field]", field=field)
            ops_name = 'step_packing_operations'
            if ops_name in EXPECTED:
                ops = env['ir.module.module'].search([('name', '=', ops_name), ('state', '=', 'installed')])
                assert ops.latest_version == EXPECTED[ops_name]
                assert Path(importlib.import_module('odoo.addons.' + ops_name).__file__).resolve().parent == Path(ROOT) / ops_name
            print('T316_REGISTRY_OK ' + json.dumps({'version': version, 'packing_menu': True,
                                                  'mixed_raw_material_form': True, 'input_trace': True}))
        print('MANAGEMENT_REGISTRY_OK ' + json.dumps({'ticket': 193, 'version': version,
              'process_menu': True, 'reception_templates': True, 'operator': scoped.uid}))
    print('MANAGEMENT_REGISTRY_OK ' + json.dumps({'ticket': 189, 'version': version, 'menu': True, 'wizard': True,
          'native_reception': True, 'business_profile': scoped.uid}))
    if 'step_application_profiles' in EXPECTED:
        name = 'step_application_profiles'
        profiles = env['ir.module.module'].search([('name', '=', name), ('state', '=', 'installed')])
        assert profiles.latest_version == EXPECTED[name]
        assert Path(importlib.import_module('odoo.addons.' + name).__file__).resolve().parent == Path(ROOT) / name
        users = scoped.ref('base.view_users_form')
        users_arch = etree.fromstring(scoped['res.users'].get_view(view_id=users.id, view_type='form')['arch'])
        assert users_arch.xpath("//page[@name='step_master_access']//field[@name='step_farm_master_access']")
        root = scoped.ref('step_application_profiles.menu_step_user_masters')
        farm_menu = scoped.ref('step_application_profiles.menu_step_user_farms')
        assert farm_menu.parent_id == root and farm_menu.action.res_model == 'step.fundo'
        assert root.id not in scoped['ir.ui.menu']._visible_menu_ids()
        print('MANAGEMENT_REGISTRY_OK ' + json.dumps({'ticket': 203, 'version': profiles.latest_version,
              'user_profile_form': True, 'native_farm_action': True, 'opt_in': True}))
finally:
    env.cr.rollback()
