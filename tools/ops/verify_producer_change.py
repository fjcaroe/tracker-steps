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
    if tuple(map(int, EXPECTED['step_packing_producer_change'].split('.'))) >= (18, 0, 1, 4, 1):
        from lxml import etree
        from native_business_profile import scoped_existing_user_environment
        domain = [('state', '=', 'done'), ('picking_type_code', '=', 'incoming'),
                  ('step_fruit_reception_kind', '=', 'packed'), ('step_fruit_reversal_id', '=', False),
                  ('fruit_tag_line_ids', '!=', False)]
        packed = env.ref('step_packing_operations.menu_packing_reception_packed')
        receipts = env['stock.picking'].search(domain, order='id desc')
        for receipt in receipts:
            profile = (receipt.company_id.user_ids & env.ref('stock.group_stock_manager').users).filtered(
                lambda user: user.id != 1 and user.active and not user.share
                and (user._step_application_levels() or {'packing': 2}).get('packing', 0) >= 2)
            if profile:
                review = scoped_existing_user_environment(env, profile[:1].id, receipt.company_id)
                receipt = receipt.with_env(review)
                if packed.id in review['ir.ui.menu']._visible_menu_ids():
                    break
        else:
            raise AssertionError('No completed packed receipt available to an existing Packing manager')
        assert packed.action.res_model == 'stock.picking'
        assert etree.fromstring(receipt.get_view(view_type='form')['arch']).xpath(
            '//button[@name="action_step_correct_packed_receipt"]')
        action = receipt.action_step_correct_packed_receipt()
        wizard = review[action['res_model']].browse(action['res_id'])
        form = etree.fromstring(wizard.get_view(view_type='form')['arch'])
        for field in ('scheduled_date', 'date_done'):
            assert form.xpath(f'//field[@name="{field}" and not(@readonly="1")]')
            assert wizard[field] == receipt[field]
        print('T390_PACKED_RECEIPT_DATE_FORM_OK', receipt.id, packed.id, wizard.id)
    if tuple(map(int, EXPECTED['step_packing_producer_change'].split('.'))) >= (18, 0, 1, 4, 2):
        from lxml import etree
        from native_business_profile import scoped_existing_user_environment
        from odoo.addons.step_producer_advances.claims import source_rows
        case_path = Path('/opt/steps-validation/private-cases/t393.json')
        if env.cr.dbname == 'CERRO_EL_PLOMO' or env.cr.dbname.startswith('MANAGEMENT_QA_CERRO_t393'):
            conversion_case = json.loads(case_path.read_text())
            receipt = env['stock.picking'].browse(conversion_case['receipt'])
            company = receipt.company_id
            profile = (company.user_ids & env.ref('stock.group_stock_manager').users).filtered(
                lambda user: user.id != 1 and user.active and not user.share
                and (user._step_application_levels() or {'packing': 2}).get('packing', 0) >= 2)
            assert profile, 'Se requiere un responsable existente de Packing e Inventario'
            review = scoped_existing_user_environment(env, profile[:1].id, company)
            receipt = receipt.with_env(review)
            packed = review.ref('step_packing_operations.menu_packing_reception_packed')
            assert packed.id in review['ir.ui.menu']._visible_menu_ids()
            assert etree.fromstring(receipt.get_view(view_type='form')['arch']).xpath(
                '//button[@name="action_step_convert_packed"]')
            completed = receipt.step_packed_conversion_ids.filtered(
                lambda converted: converted.state == 'done')
            existing = completed.fruit_tag_line_ids.package_id.filtered(
                lambda tag: tag.name in conversion_case['tags'])
            if existing:
                assert len(existing) == len(conversion_case['tags'])
                assert abs(sum(existing.mapped('step_actual_kg')) - conversion_case['kilos']) < 0.001
                assert all(tag.step_tag_kind == 'C' for tag in existing)
                assert set(existing.step_tag_line_ids.source_package_id.ids).issubset(
                    set(receipt.fruit_tag_line_ids.package_id.ids))
                process = review.ref('step_packing_operations.menu_packing_reception_process')
                assert process.id in review['ir.ui.menu']._visible_menu_ids()
                assert etree.fromstring(completed[:1].get_view(view_type='form')['arch']).xpath(
                    '//field[@name="step_packed_conversion_of_id"]')
                print('T393_EXISTING_CONVERSION_OK', receipt.id, completed.ids, len(existing),
                      conversion_case['kilos'])
            else:
                action = receipt.action_step_convert_packed()
                wizard = review[action['res_model']].browse(action['res_id'])
                form = etree.fromstring(wizard.get_view(view_type='form')['arch'])
                for name in ('product_id', 'packaging_id', 'selected', 'boxes'):
                    assert form.xpath(f'//field[@name="{name}"]')
                lines = wizard.line_ids.filtered(lambda line: line.receipt_line_id.tag_number in conversion_case['tags'])
                assert len(lines) == len(conversion_case['tags'])
                print('T393_PACKED_CONVERSION_FORM_OK', receipt.id, packed.id, wizard.id, len(lines))
                if env.cr.dbname.startswith('MANAGEMENT_QA_'):
                    purchase = env['purchase.order'].browse(conversion_case['orders'])
                    commercial_fields = ['state', 'step_fruit_state', 'step_fruit_tag_ids', 'amount_total', 'order_line']
                    before = purchase.read(commercial_fields)
                    source_before = [source_rows(order) for order in purchase]
                    original_moves = receipt.move_line_ids.sorted('id').read(['product_id', 'quantity', 'result_package_id', 'lot_id'])
                    original_rows = receipt.fruit_tag_line_ids.sorted('id').read(['package_id', 'product_id', 'kilos', 'box_count'])
                    lines.selected = True
                    wizard.write({'product_id': conversion_case['product'], 'packaging_id': conversion_case['packaging'],
                                  'reason': 'QA393 conversión en copia privada'})
                    new = review['stock.picking'].browse(wizard.action_apply()['res_id'])
                    assert new.state == 'done' and new.step_packed_conversion_of_id == receipt
                    assert new.fruit_guide_number == receipt.fruit_guide_number
                    assert set(new.fruit_tag_line_ids.mapped('tag_number')) == set(conversion_case['tags'])
                    assert abs(sum(new.fruit_tag_line_ids.mapped('kilos')) - conversion_case['kilos']) < 0.001
                    assert purchase.read(commercial_fields) == before
                    assert [source_rows(order) for order in purchase] == source_before
                    assert receipt.move_line_ids.sorted('id').read(['product_id', 'quantity', 'result_package_id', 'lot_id']) == original_moves
                    assert receipt.fruit_tag_line_ids.sorted('id').read(['package_id', 'product_id', 'kilos', 'box_count']) == original_rows
                    reader = review['step.external.packing.process.import'].new({})
                    for tag in new.fruit_tag_line_ids.package_id:
                        row = dict(number=1, tag=tag.name, guide=new.fruit_guide_number, species=tag.especie_id.name,
                                   variety=tag.variedad_id.name, fruit_type={'conventional': 'Convencional', 'organic': 'Organica'}[tag.fruit_type],
                                   boxes=tag.step_actual_boxes, kilos=tag.step_actual_kg)
                        source, current = reader._find_input(row)
                        assert source == tag and current == tag
                        assert abs(reader._check_input(tag, row) - tag.step_actual_kg) < 0.001
                    print('T393_REAL_PACKED_CONVERSION_OK', new.id, len(new.fruit_tag_line_ids), conversion_case['kilos'])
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
            groups = read_groups(contents)
            expected = sum(tag['attributes'][19] for group in groups.values() for tag in group['targets'].values())
            repacks = scoped['step.packing.repack']
            existing = repacks.search([('company_id', '=', company.id), ('excel_folio', 'in', list(groups))])
            if existing and len(existing) == len(groups) and all(row.state == 'done' for row in existing):
                # Revisions run against fresh copies that may already contain
                # the customer's completed first import. Keep its folio and
                # historical distribution and use its current available output
                # for the new partial-stock walkthrough.
                imported = existing
                assert sum(imported.line_ids.mapped('excel_target_boxes')) == expected
                source_kg = sum(imported.line_ids.mapped('kilos'))
                print('T385_REAL_WORKBOOK_PREVIOUSLY_VALIDATED', len(imported.source_tag_ids), expected, source_kg)
            else:
                assert not existing, 'The real workbook has a draft; preserve it and review its available stock first.'
                # Resolve the explicit correction master in an isolated copy.
                process = scoped['step.packing.process.type'].search([
                    ('name', '=', case_data['test_process']), ('step_category', '=', 'correction'),
                    ('company_id', 'in', [False, company.id])], limit=1)
                if not process:
                    process = scoped['step.packing.process.type'].create({
                        'name': case_data['test_process'], 'step_category': 'correction', 'company_id': company.id})
                wizard = scoped['step.packing.repack.excel'].create({
                    'file': base64.b64encode(contents), 'filename': 'case.xlsx',
                    'process_type_id': process.id, 'packing_partner_id': case_data['partner'],
                    'packing_line_id': case_data['line']})
                wizard.action_preview()
                imported = repacks.browse(wizard.action_import()['res_id'])
                source_kg = sum(imported.source_tag_ids.mapped('step_actual_kg'))
                imported.action_validate()
                assert imported.state == 'done' and sum(imported.target_tag_ids.mapped('step_actual_boxes')) == expected
                assert sum(imported.target_tag_ids.mapped('step_actual_kg')) == source_kg
                assert all(tag.step_tag_state == 'repalletized' for tag in imported.source_tag_ids)
                assert wizard.action_import()['res_id'] == imported.id
                print('T385_REAL_WORKBOOK_OK', len(imported.source_tag_ids), expected, source_kg)
            if tuple(map(int, EXPECTED['step_packing_producer_change'].split('.'))) >= (18, 0, 1, 4, 0):
                from io import BytesIO
                from openpyxl import Workbook
                from odoo.exceptions import UserError
                from odoo.addons.step_packing_producer_change.models.repack_excel_reader import HEADERS
                source = imported.target_tag_ids.filtered(lambda tag: tag.step_tag_state == 'validated'
                    and tag.step_actual_boxes >= 2 and not tag.step_reserved_ids and not tag.step_export_shipment_ids
                    and not tag.step_guide_ids)[:1]
                assert source, 'The customer workbook has no available validated output to exercise partial repalletizing.'
                origin = imported.filtered(lambda rec: source in rec.target_tag_ids)[:1]
                original = origin.line_ids.read(['quantity', 'boxes', 'kilos', 'source_package_id', 'target_package_id'])
                boxes, kilos, name = source.step_actual_boxes, source.step_actual_kg, source.name

                def partial_wizard(suffix, amount, weight):
                    book = Workbook()
                    sheet = book.active
                    sheet.append(list(HEADERS))
                    sheet.append([f'QA-T385-{origin.id}-{suffix}', origin.date, origin.process_type_id.name,
                        origin.packing_partner_id.name, origin.packing_line_id.name, name, source.step_tag_kind,
                        None, None, None, None, amount, weight, f'QA-T385-{source.id}-{suffix}',
                        source.step_tag_kind, None, None, None, None, amount, weight])
                    stream = BytesIO()
                    book.save(stream)
                    book.close()
                    return scoped['step.packing.repack.excel'].create({
                        'file': base64.b64encode(stream.getvalue()), 'filename': 'partial.xlsx',
                        'process_type_id': origin.process_type_id.id, 'packing_partner_id': origin.packing_partner_id.id,
                        'packing_line_id': origin.packing_line_id.id})

                first = partial_wizard('A', boxes / 2, kilos / 2)
                first.action_preview()
                assert 'saldo previsto' in first.preview
                first_repack = repacks.browse(first.action_import()['res_id'])
                first_repack.action_validate()
                assert source.name == name and source.step_tag_state == 'validated'
                assert source.step_actual_boxes == boxes / 2 and source.step_actual_kg == kilos / 2
                assert first_repack.target_tag_ids.step_actual_boxes == boxes / 2
                assert first_repack.target_tag_ids.step_actual_kg == kilos / 2
                assert first.action_import()['res_id'] == first_repack.id
                try:
                    partial_wizard('OVER', boxes, kilos).action_preview()
                except UserError:
                    pass
                else:
                    raise AssertionError('Overdraw of existing real stock accepted')
                second = partial_wizard('B', boxes / 2, kilos / 2)
                second_repack = repacks.browse(second.action_import()['res_id'])
                second_repack.action_validate()
                assert source.step_tag_state == 'repalletized' and not sum(source.quant_ids.mapped('quantity'))
                assert sum((first_repack | second_repack).target_tag_ids.mapped('step_actual_kg')) == kilos
                assert origin.state == 'done' and origin.line_ids.read(['quantity', 'boxes', 'kilos',
                    'source_package_id', 'target_package_id']) == original
                print('T385_REAL_PARTIAL_WORKBOOK_OK', boxes, kilos, 'first_balance', boxes / 2, kilos / 2)
        print('T385_REPACK_EXCEL_FORM_OK', menu.id, menu.action.id)
    if tuple(map(int, EXPECTED['step_packing_producer_change'].split('.'))) >= (18, 0, 1, 4, 4):
        from lxml import etree
        from native_business_profile import scoped_existing_user_environment
        from odoo.addons.step_producer_advances.claims import source_rows
        from odoo.exceptions import UserError
        case_path = Path('/opt/steps-validation/private-cases/t399.json')
        if env.cr.dbname == 'CERRO_EL_PLOMO' or env.cr.dbname.startswith('MANAGEMENT_QA_CERRO_t399'):
            spec = json.loads(case_path.read_text())
            receipt = env['stock.picking'].browse(spec['receipt']).exists()
            company = receipt.company_id
            profile = (company.user_ids & env.ref('stock.group_stock_manager').users
                       & env.ref('account.group_account_user').users).filtered(
                lambda u: u.active and not u.share and u.id != 1
                and (u._step_application_levels() or {'packing': 2}).get('packing', 0) >= 2)
            assert profile, 'A Packing and accounting manager is required'
            review = scoped_existing_user_environment(env, profile[:1].id, company)
            receipt = receipt.with_env(review)
            menu = review.ref('step_packing_operations.menu_packing_reception_packed')
            assert menu.id in review['ir.ui.menu']._visible_menu_ids()
            assert etree.fromstring(receipt.get_view(view_type='form')['arch']).xpath(
                '//button[@name="action_step_cancel_packed_receipt"]')
            if not receipt.step_fruit_reversal_id:
                action = receipt.action_step_cancel_packed_receipt()
                wizard = review[action['res_model']].with_context(action['context']).create({'reason': 'QA T399 duplicate'})
                assert etree.fromstring(wizard.get_view(view_type='form')['arch']).xpath('//field[@name="reason"]')
                if env.cr.dbname.startswith('MANAGEMENT_QA_'):
                    tags = receipt.fruit_tag_line_ids.package_id
                    draft = review['purchase.order'].browse(spec['draft'])
                    old_rows = source_rows(draft)
                    other_rows = [row for row in old_rows if row['tag_id'] not in tags.ids]
                    old_moves = receipt.move_line_ids.read(['quantity', 'product_id', 'owner_id', 'result_package_id'])
                    other_receipt = review['stock.picking'].browse(spec['other_receipt'])
                    other_moves = other_receipt.move_line_ids.read(['quantity', 'product_id', 'owner_id', 'result_package_id'])
                    wizard.action_apply()
                    assert receipt.step_fruit_reversal_id.state == 'done'
                    assert tags.step_tag_state == 'void' and not tags.quant_ids.filtered(lambda q: q.quantity or q.reserved_quantity)
                    assert receipt.move_line_ids.read(['quantity', 'product_id', 'owner_id', 'result_package_id']) == old_moves
                    assert other_receipt.move_line_ids.read(['quantity', 'product_id', 'owner_id', 'result_package_id']) == other_moves
                    assert draft.step_fruit_state == 'draft' and not draft.invoice_ids
                    assert source_rows(draft) == other_rows
                    assert draft.currency_id.is_zero(draft.amount_untaxed - sum(row['amount'] for row in other_rows))
                    try:
                        wizard.action_apply()
                    except UserError:
                        pass
                    else:
                        raise AssertionError('Duplicate annulment accepted')
                    print('T399_REAL_RECEIPT_AND_DRAFT_OK', receipt.id, len(other_rows), draft.amount_untaxed)
            print('T399_CANCEL_FORM_OK', receipt.id, menu.id)
    if tuple(map(int, EXPECTED['step_packing_producer_change'].split('.'))) >= (18, 0, 1, 4, 5):
        from lxml import etree
        from native_business_profile import scoped_existing_user_environment
        from odoo.addons.step_producer_advances.claims import source_rows
        from odoo.addons.step_packing_producer_change.models.packed_to_process import _MONTHLY_RECEIPTS
        if env.cr.dbname == 'CERRO_EL_PLOMO' or env.cr.dbname.startswith('MANAGEMENT_QA_CERRO_t400'):
            spec = json.loads(Path('/opt/steps-validation/private-cases/t400.json').read_text())
            order = env['purchase.order'].browse(spec['draft']).exists()
            orig = env['stock.picking'].browse(spec['original']).exists()
            raw = env['stock.picking'].browse(spec['converted']).exists()
            profile = (order.company_id.user_ids & env.ref('account.group_account_user').users).filtered(
                lambda u: u.id != 1 and u.active and not u.share and
                (u._step_application_levels() or {'packing': 2}).get('packing', 0) >= 2)
            assert profile, 'An existing Packing and accounting profile is required'
            review = scoped_existing_user_environment(env, profile[:1].id, order.company_id)
            order, orig, raw = order.with_env(review), orig.with_env(review), raw.with_env(review)
            view = review.ref('step_packing_fruit_proforma.fruit_proforma_form')
            assert etree.fromstring(order.get_view(view_id=view.id, view_type='form')['arch']).xpath(
                '//button[@name="action_step_update_converted_fruit"]')
            assert raw.step_packed_conversion_of_id == orig
            originals, converted = orig.fruit_tag_line_ids.package_id, raw.fruit_tag_line_ids.package_id
            assert originals._step_converted_raw_tags(order.company_id) == converted
            assert len(originals) == len(converted) == spec['tags']
            if env.cr.dbname.startswith('MANAGEMENT_QA_'):
                before = source_rows(order)
                affected = [r for r in before if r['tag_id'] in originals.ids]
                if affected:
                    assert len(affected) == spec['tags']
                    other = [r for r in before if r['tag_id'] not in originals.ids + converted.ids]
                    original_stock = orig.move_line_ids.read(['quantity', 'product_id', 'owner_id', 'result_package_id'])
                    raw_stock = raw.move_line_ids.read(['quantity', 'product_id', 'owner_id', 'result_package_id'])
                    amount = order.amount_untaxed
                    order.action_step_update_converted_fruit()
                    after = source_rows(order)
                    assert not order.step_fruit_tag_ids & originals
                    assert converted <= order.step_fruit_tag_ids
                    assert [r for r in after if r['tag_id'] not in converted.ids] == other
                    rows = [r for r in after if r['tag_id'] in converted.ids]
                    assert len(rows) == spec['tags'] and all(r['receipt_id'] == raw.id for r in rows)
                    assert abs(sum(r['quantity'] for r in rows) - spec['kilos']) < 0.005
                    assert order.amount_untaxed == amount and not order.invoice_ids
                    assert orig.move_line_ids.read(['quantity', 'product_id', 'owner_id', 'result_package_id']) == original_stock
                    assert raw.move_line_ids.read(['quantity', 'product_id', 'owner_id', 'result_package_id']) == raw_stock
                    order.action_step_update_converted_fruit()
                    assert source_rows(order) == after
                    print('T400_REAL_DRAFT_CONVERSION_OK', order.id, len(rows), sum(r['quantity'] for r in rows), amount)
            print('T400_CONVERTED_BILLING_FORM_OK', order.id)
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
