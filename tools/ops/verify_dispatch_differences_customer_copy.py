"""Verify the T384 shipment differences and real workbook on a private Cerro copy.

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
    assert len(shipment) == 1 and shipment.state == 'validated'
    assert shipment.sales_program_id.state == 'current'
    assert shipment.sales_program_id.partner_id == document['receiver'] == shipment.receiver_id
    assert not shipment.origin_port_id and not shipment.destination_port_id
    assert shipment.destination_country_id == document['country']
    assert shipment.transport_type == document['transport']
    assert shipment.season_id == tags.step_export_season_id and shipment.species_id == tags.especie_id
    try:
        wizard.action_import()
    except UserError as error:
        message = str(error)
        for fragment in ('Puerto de embarque', 'Puerto de destino', 'Sin informar',
                         document['origin'].display_name, document['destination'].display_name):
            assert fragment in message, message
        for fragment in ('Estado del embarque', 'Recibidor', 'País de destino', 'Tipo de embarque', 'Temporada', 'Especie'):
            assert fragment not in message, message
        print('T384_ACTUAL_DIFFERENCES_OK', json.dumps({'shipment': number, 'message': message}, ensure_ascii=False))
    else:
        raise AssertionError('The instruction without ports was accepted')
    print('T384_ACTUAL_SEASON_OK', json.dumps({'sha256': hashlib.sha256(WORKBOOK_DATA).hexdigest(),
        'shipment': number, 'tags': len(tags), 'boxes': 1200, 'kg': 3000}))

    # Complete the two logistics fields only on the isolated copy.
    shipment.write({'origin_port_id': document['origin'].id, 'destination_port_id': document['destination'].id})
    result = wizard.action_import()
    packing = prepared_scope.env['step.export.packing.list'].search(result['domain'])
    assert len(packing) == 1 and packing.shipment_id == shipment and packing.tag_ids == tags
    assert packing.guide_id.state == 'confirmed' and packing.guide_id.picking_id.state == 'done'
    assert set(tags.mapped('step_tag_state')) == {'dispatched'}
    assert prepared_scope.env['step.export.packing.list'].search(wizard.action_import()['domain']) == packing
    print('T384_ACTUAL_DISPATCH_OK', json.dumps({'shipment': number, 'tags': len(tags),
        'ports_completed_in_copy': True, 'native_stock': True, 'retry': True}))
finally:
    env.cr.rollback()
    print('T384_CUSTOMER_COPY_ROLLBACK_OK')
