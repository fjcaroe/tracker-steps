"""Verify the installed native repacking flow with a rolled-back transaction."""
import importlib,json
from pathlib import Path
from odoo.addons.step_packing_producer_change.tests.test_producer_change import ProducerChangeCase
try:
    for name,version in EXPECTED.items():
        module=env['ir.module.module'].search([('name','=',name)])
        assert module.state=='installed' and module.latest_version==version
        assert Path(importlib.import_module('odoo.addons.'+name).__file__).resolve().parent==Path(ROOT)/name
    env=env(context=dict(env.context,tracking_disable=True,no_reset_password=True,mail_create_nosubscribe=True))
    case=ProducerChangeCase('test_change_stock_traceability_and_print')
    case.env=env
    case.cr=env.cr
    for name in ('test_change_stock_traceability_and_print','test_normal_repack_inherits_and_rejects_new_change','test_company_scope_and_effective_form'):
        getattr(case,name)()
    from odoo.addons.step_packing_producer_change.tests.test_receipt_producer import ReceiptProducerCase
    receipt_case = ReceiptProducerCase('test_received_producer_stock_history_and_repeat')
    receipt_case.env, receipt_case.cr = env, env.cr
    receipt_case.wh = env['stock.warehouse'].search([('company_id', '=', env.company.id)], limit=1)
    env.company.step_fruit_inventory_enabled = True
    receipt_case.producer = env['res.partner'].create({'name': 'QA246 productor', 'is_productor': True})
    receipt_case.fundo = env['step.fundo'].create({'name': 'QA246 fundo', 'partner_id': receipt_case.producer.id,
                                                'company_id': env.company.id})
    receipt_case.species = env['step.especie'].create({'name': 'QA246 especie', 'type_especie': 'frutal', 'group_especie': 'fruta_h'})
    kg = env.ref('uom.product_uom_kgm')
    receipt_case.product = env['product.product'].create({'name': 'QA246 fruta kg', 'is_storable': True,
        'uom_id': kg.id, 'uom_po_id': kg.id})
    receipt_case.packaging = env['product.packaging'].create({'name': 'QA246 caja', 'product_id': receipt_case.product.id, 'qty': 8})
    for name in ('test_received_producer_stock_history_and_repeat', 'test_reservations_remain_on_same_stock',
                 'test_internal_transfer_is_still_inventory', 'test_processed_dispatched_partial_and_missing_stock_rejected',
                 'test_stale_and_direct_changes_rejected', 'test_foreign_producer_and_read_only_user_rejected',
                 'test_forms_both_entry_points', 'test_inventory_manager_can_apply_without_sudo',
                 'test_legacy_native_receipt_without_new_origin_field',
                 'test_owned_fruit_uses_native_valuation_without_extra_inventory_restriction',
                 'test_pending_transfer_keeps_corrected_owner_on_completion',
                 'test_pending_mixed_transfer_preserves_other_receipts_owner',
                 'test_pending_mixed_transfer_preserves_unowned_company_stock'):
        with env.cr.savepoint():
            getattr(receipt_case, name)()
    if 'step_producer_advances' in EXPECTED:
        from lxml import etree
        from odoo.addons.step_producer_advances.claims import source_rows
        packed = env.ref('step_inventory_packing.menu_steps_fruit_packed_reception')
        assert packed.action.res_model == 'stock.picking'
        form = etree.fromstring(env['stock.picking'].get_view(view_type='form')['arch'])
        assert form.xpath('//button[@name="action_step_correct_packed_receipt"]')
        if env.cr.dbname == 'CERRO_EL_PLOMO' or env.cr.dbname.startswith('MANAGEMENT_QA_CERRO_t354'):
            case = json.loads(Path('/opt/steps-validation/private-cases/t354.json').read_text())
            receipt = env['stock.picking'].search([('name', '=', case['receipt']), ('state', '=', 'done'),
                                                    ('step_fruit_reception_kind', '=', 'packed')])
            receipt.ensure_one()
            company = receipt.company_id
            profile = company.user_ids & env.ref('stock.group_stock_manager').users & env.ref('account.group_account_user').users
            profile = profile.filtered(lambda u: u.active and not u.share
                                       and (u._step_application_levels() or {'packing': 2}).get('packing', 0) >= 2)
            assert profile, 'Se requiere un perfil existente de Inventario, Contabilidad y Packing'
            review = env(user=profile[:1].id, su=False, context=dict(env.context, allowed_company_ids=company.ids))
            receipt = receipt.with_env(review)
            assert packed.id in review['ir.ui.menu']._visible_menu_ids()
            assert etree.fromstring(receipt.get_view(view_type='form')['arch']).xpath('//button[@name="action_step_correct_packed_receipt"]')
            draft = review['purchase.order'].search([('company_id', '=', company.id), ('name', '=', case['advance'])])
            draft.ensure_one()
            assert draft.step_fruit_state == 'draft' and not draft.invoice_ids
            if env.cr.dbname.startswith('MANAGEMENT_QA_'):
                originals = receipt.move_line_ids.read(['quantity', 'product_id', 'owner_id', 'result_package_id'])
                other_sources = sorted((row for row in source_rows(draft) if row['receipt_id'] != receipt.id),
                                       key=lambda row: row['tag_line_id'])
                action = receipt.action_step_correct_packed_receipt()
                wizard = review[action['res_model']].browse(action['res_id'])
                prior = receipt.fruit_guide_number or 'GUIA'
                wizard.write({'guide_number': prior + '-QA354', 'reason': 'QA354 guía y borrador en copia'})
                wizard.action_apply()
                assert receipt.fruit_guide_number == prior + '-QA354'
                assert receipt.move_line_ids.read(['quantity', 'product_id', 'owner_id', 'result_package_id']) == originals
                affected = [row for row in source_rows(draft) if row['receipt_id'] == receipt.id]
                assert len(affected) == case['tags'] and all(row['receipt_guides'] == [receipt.fruit_guide_number] for row in affected)
                assert sorted((row for row in source_rows(draft) if row['receipt_id'] != receipt.id),
                              key=lambda row: row['tag_line_id']) == other_sources
                assert draft.step_fruit_state == 'draft' and not draft.invoice_ids
                print('PACKED_RECEPTION_DRAFT_REGENERATED')
            print('PACKED_RECEPTION_FORM_OK')
    if tuple(map(int, EXPECTED['step_packing_producer_change'].split('.'))) >= (18, 0, 1, 3, 0):
        from lxml import etree
        from native_business_profile import scoped_business_environment
        review = scoped_business_environment(env)
        menu = review.ref('step_packing_producer_change.menu_repack_excel')
        assert menu.id in review['ir.ui.menu']._visible_menu_ids()
        assert menu.action.res_model == 'step.packing.repack.excel'
        view = etree.fromstring(review['step.packing.repack.excel'].get_view(view_type='form')['arch'])
        assert view.xpath('//button[@name="action_preview"]') and view.xpath('//button[@name="action_import"]')
        form = etree.fromstring(review['step.packing.repack'].get_view(view_type='form')['arch'])
        assert form.xpath('//field[@name="excel_folio"]') and form.xpath('//field[@name="excel_target_product_id"]')
        if env.cr.dbname.startswith('MANAGEMENT_QA_CERRO_t385'):
            import base64
            from odoo.addons.step_packing_producer_change.models.repack_excel_reader import read_groups
            case_path = Path('/opt/steps-validation/private-cases/t385')
            case_data = json.loads((case_path / 'case.json').read_text())
            contents = (case_path / 'plan.xlsx').read_bytes()
            company = env['res.company'].browse(case_data['company'])
            scoped = scoped_business_environment(env, company=company)
            # A correction type listed in the customer workbook does not
            # exist in the branch yet. Simulate the explicit master selection
            # in this isolated copy only, using the existing line and partner.
            process = scoped['step.packing.process.type'].create({
                'name': case_data['test_process'], 'step_category': 'correction',
                'company_id': company.id})
            wizard = scoped['step.packing.repack.excel'].create({
                'file': base64.b64encode(contents), 'filename': 'case.xlsx',
                'process_type_id': process.id, 'packing_partner_id': case_data['partner'],
                'packing_line_id': case_data['line']})
            groups = read_groups(contents)
            expected = sum(tag['attributes'][19] for group in groups.values() for tag in group['targets'].values())
            wizard.action_preview()
            imported = scoped['step.packing.repack'].browse(wizard.action_import()['res_id'])
            source_kg = sum(imported.source_tag_ids.mapped('step_actual_kg'))
            imported.action_validate()
            assert imported.state == 'done' and sum(imported.target_tag_ids.mapped('step_actual_boxes')) == expected
            assert sum(imported.target_tag_ids.mapped('step_actual_kg')) == source_kg
            assert all(tag.step_tag_state == 'repalletized' for tag in imported.source_tag_ids)
            assert wizard.action_import()['res_id'] == imported.id
            print('T385_REAL_WORKBOOK_OK', len(imported.source_tag_ids), expected, source_kg)
        print('T385_REPACK_EXCEL_FORM_OK', menu.id, menu.action.id)
    if '/steps-validation/' in ROOT:
        # The private test HTTP service has stopped before this rollback probe.
        # Serve static report assets/barcodes from the existing local destination.
        env['ir.config_parameter'].sudo().set_param('report.url', 'https://desarrollo.stepsapp.cl' if '/management_development_' in ROOT else 'https://cerroelplomo.stepsapp.cl')
        pdf,_=env['ir.actions.report']._render_qweb_pdf('step_inventory_fruit_tag.action_report_fruit_tag',case.target.ids)
        assert pdf.startswith(b'%PDF')
        (Path(ROOT).parent/'t87-tarja.pdf').write_bytes(pdf)
    print('MANAGEMENT_REGISTRY_OK '+json.dumps({'ticket_id':246,'versions':EXPECTED,'forms':True,'menus':True,'stock':True,'traceability':True,'printed_producer':True,'company_security':True,'receipt_and_c_tag':True,'reservations':True,'internal_transfers':True,'original_moves_preserved':True}))
finally:
    env.cr.rollback()
