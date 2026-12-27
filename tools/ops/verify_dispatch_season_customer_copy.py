"""Rehearse T384's attached workbook on the private migrated Cerro copy only.

Run in Odoo shell with WORKBOOK_DATA containing the exact attachment bytes.
"""
import base64
import hashlib
import json

from odoo.exceptions import UserError
from native_business_profile import scoped_existing_user_environment

assert env.cr.dbname.startswith('MANAGEMENT_QA_CERRO_')
assert not env['ir.cron'].search_count([('active', '=', True)])
assert not env['ir.mail_server'].search_count([('active', '=', True)])

try:
    candidates = env['step.packing.dispatch.excel'].sudo().search([('preview', '!=', False)], order='id desc')
    wizard = candidates.filtered(lambda w: w.file and base64.b64decode(w.file) == WORKBOOK_DATA)[:1]
    assert wizard, 'No saved reviewed wizard matches the exact attached workbook'
    scoped = scoped_existing_user_environment(env, wizard.create_uid.id, wizard.company_id)
    scoped = scoped(context=dict(scoped.context, lang=scoped.user.lang, tz=scoped.user.tz))
    wizard = scoped[wizard._name].browse(wizard.id)
    wizard.action_preview()
    prepared_scope, documents = wizard._prepare()
    assert len(documents) == 1
    document = documents[0]
    tags = document['tags']
    assert len(tags) == 7 and tags.step_export_season_id.name == 'T2627'
    assert len(tags.especie_id) == 1
    assert sum(tags.mapped('box_count')) == 1200
    assert sum(tags.mapped('step_actual_kg')) == 3000
    number = document['key'][1]
    matrix = wizard.company_id.root_id
    shipment = prepared_scope.env['step.export.export'].with_company(matrix).search([
        ('company_id', '=', matrix.id), ('shipment_number', '=', number)])
    assert len(shipment) == 1 and shipment.state == 'draft'
    assert not shipment.sales_program_id
    try:
        wizard.action_import()
    except UserError as error:
        message = str(error)
        for fragment in ('Estado del embarque', 'Instructivo', 'Validado',
                         'Puerto de embarque', 'Puerto de destino', 'Sin informar',
                         document['origin'].display_name, document['destination'].display_name):
            assert fragment in message, message
        print('T384_ACTUAL_DIFFERENCES_OK', json.dumps({'shipment': number, 'message': message}, ensure_ascii=False))
    else:
        raise AssertionError('An unvalidated instruction was accepted')
    programs = shipment.env['step.export.sales.program'].search([
        ('state', '=', 'current'), ('partner_id', '=', document['receiver'].id),
        ('season_id', '=', tags.step_export_season_id.id), ('species_id', '=', tags.especie_id.id),
        ('company_id', '=', matrix.id)])
    assert not programs, 'A matching business program is now available; inspect it before retry'
    print('T384_ACTUAL_SEASON_OK', json.dumps({'sha256': hashlib.sha256(WORKBOOK_DATA).hexdigest(),
        'shipment': number, 'tags': len(tags), 'boxes': 1200, 'kg': 3000,
        'native_draft_requires_program': True}))

    # Only in the neutralized copy, supply the missing program and ports so
    # the same real workbook can exercise the confirmed guide and stock flow.
    template = shipment.env['step.export.sales.program'].search([
        ('company_id', '=', matrix.id), ('state', '=', 'current'),
        ('season_id', '=', tags.step_export_season_id.id), ('species_id', '=', tags.especie_id.id)], limit=1)
    assert template
    test_program = template.copy({'name': 'QA T384 temporary program', 'partner_id': document['receiver'].id,
        'state': 'created', 'product_id': tags.step_tag_line_ids.product_id.id,
        'packaging_id': tags.step_packaging_id.id})
    test_program.action_validate()
    test_program.action_activate()
    shipment.write({'sales_program_id': test_program.id, 'origin_port_id': document['origin'].id,
        'destination_port_id': document['destination'].id})
    shipment.action_validate_shipment()
    result = wizard.action_import()
    packing = prepared_scope.env['step.export.packing.list'].search(result['domain'])
    assert len(packing) == 1 and packing.shipment_id == shipment and packing.tag_ids == tags
    assert packing.guide_id.state == 'confirmed' and packing.guide_id.picking_id.state == 'done'
    assert set(tags.mapped('step_tag_state')) == {'dispatched'}
    assert prepared_scope.env['step.export.packing.list'].search(wizard.action_import()['domain']) == packing
    print('T384_ACTUAL_DISPATCH_OK', json.dumps({'shipment': number, 'tags': len(tags),
        'temporary_program_in_copy': True, 'native_stock': True, 'retry': True}))
finally:
    env.cr.rollback()
    print('T384_CUSTOMER_COPY_ROLLBACK_OK')
