"""Record T379 internally after exact-package, browser and reported-case proofs.

No email, notification, invoice or business document is sent or created.
"""
import argparse
import json
from pathlib import Path
import re
import xmlrpc.client


def marked(text, marker):
    return [json.loads(line[len(marker):]) for line in text.splitlines() if line.startswith(marker)]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('evidence', type=Path)
    args = parser.parse_args()
    root = args.evidence
    bundle = root / 'evidence' / 't379'
    identities = set()
    for target in ('development', 'cerro', 'qa-cerro'):
        proof = json.loads((bundle / (target + '-qa.json')).read_text())
        receipt = json.loads((bundle / (target + '-deployment.json')).read_text())
        identity = proof['commit'], proof['release_sha256']
        assert identity == (receipt['commit'], receipt['sha256'])
        identities.add(identity)
        assert re.search(r'0 failed, 0 error\(s\) of 53 tests',
                         (bundle / (target + '-qa.log')).read_text())
        text = (bundle / (target + '-live.log')).read_text()
        live, = marked(text, 'MANAGEMENT_REGISTRY_OK ')
        assert live['ticket'] == 379 and live['version'] == '18.0.1.2.8'
        assert live['invoiced_fruit_acceptance'] and live['ui']['effective_forms']
        assert 'MANAGEMENT_VERIFY_OK ' in text
    assert len(identities) == 1
    pair = json.loads((root / 'pair.json').read_text())
    for key in ('version', 'sha256'):
        assert pair['cerro']['step_producer_advances'][key] == pair['qa-cerro']['step_producer_advances'][key]
    isolation = (root / 'evidence' / 'qa-final-isolation.log').read_text()
    assert all(item in isolation for item in (
        'CUSTOMER_QA_VERIFY_OK', 'CUSTOMER_QA_EGRESS_BLOCKED', 'CUSTOMER_QA_SOURCE_DB_DENIED'))
    browser = json.loads((root / 'browser-review.json').read_text(encoding='utf-8'))
    assert browser['menu_and_form_reviewed'] and browser['cancelled_without_preparing']
    assert browser['checkbox_default'] is False and browser['backend_commit'] == next(iter(identities))[0]
    case, = marked((root / 'rehearsal.log').read_text(), 'ADVANCE_REQUEST_OK ')
    assert case['source_count'] > 0 and case['retry_same_documents']
    assert case['monthly_preserved'] and case['stock_and_accounting_preserved']

    config = json.loads((Path.home() / '.odoo/helpdesk_api.json').read_text(encoding='utf-8-sig'))
    url = config.get('url', 'https://soporte.stepsapp.cl').rstrip('/')
    assert url.startswith('https://')
    uid = xmlrpc.client.ServerProxy(url + '/xmlrpc/2/common').authenticate(
        config['db'], config['username'], config['api_key'], {})
    assert uid
    server = xmlrpc.client.ServerProxy(url + '/xmlrpc/2/object')
    context = {'tracking_disable': True, 'mail_notrack': True, 'mail_create_nosubscribe': True,
               'mail_notify_force_send': False, 'mail_auto_subscribe_no_notify': True}

    def call(model, method, values, options=None):
        return server.execute_kw(config['db'], uid, config['api_key'], model, method, values,
                                 dict({'context': context}, **(options or {})))

    ticket = call('helpdesk.ticket', 'read', [[379]], {'fields': ['stage_id', 'sla_ids', 'sla_status_ids']})[0]
    # Urgent tickets can carry native SLA targets; closing must let Odoo
    # update them normally, without removing or editing their configuration.
    assert ticket['stage_id'][0] == 2
    model = call('ir.model', 'search', [[('model', '=', 'helpdesk.ticket')]])
    assert not call('base.automation', 'search_count', [[('model_id', 'in', model), ('active', '=', True)]])
    meta = call('mail.message', 'fields_get', [], {'attributes': ['type']})
    fields = ['id', 'message_type', 'attachment_ids'] + (['step_wa_inbound'] if 'step_wa_inbound' in meta else [])
    newer = call('mail.message', 'search_read', [[('model', '=', 'helpdesk.ticket'), ('res_id', '=', 379),
                  ('id', '>', 11910)]], {'fields': fields})
    assert not [m for m in newer if m['message_type'] in ('comment', 'email')
                or m['attachment_ids'] or m.get('step_wa_inbound')], 'Review new human responses first'
    delivery_domain = [('mail_message_id.model', '=', 'helpdesk.ticket'), ('mail_message_id.res_id', '=', 379)]
    deliveries = {name: set(call(name, 'search', [delivery_domain])) for name in ('mail.notification', 'mail.mail')}
    author = call('res.users', 'read', [[uid]], {'fields': ['partner_id']})[0]['partner_id'][0]
    subtype = call('ir.model.data', 'search_read', [[('module', '=', 'mail'), ('name', '=', 'mt_note')]],
                   {'fields': ['res_id']})[0]['res_id']
    body = (
        '<p>T379 resuelto y verificado en Cerro producción. Homologado en Desarrollo y QA-Cerro, '
        'con respaldo previo y sin modificar las facturas, proformas mensuales ni existencias anteriores.</p>'
        '<p>En Productores → Anticipos → Preparar anticipos, una proforma mensual sin factura ya no bloquea '
        'el anticipo. Para fruta con factura de compra vinculada, marque “Acepto generar anticipos sobre '
        'fruta ya facturada”. La aceptación queda guardada en la proforma. Se conserva el control que '
        'evita anticipar dos veces los mismos kilos.</p>'
        '<p>159 pruebas sin fallos en copias frescas. El período y la lista del formulario adjunto se '
        'ensayaron en la copia de Cerro; el reintento devolvió las mismas proformas y conservó los '
        'documentos mensuales, la contabilidad y el inventario. Menú y nueva opción comprobados en '
        'el navegador de Cerro. Las operaciones de ensayo fueron revertidas.</p>')
    note = call('mail.message', 'create', [{'model': 'helpdesk.ticket', 'res_id': 379,
        'message_type': 'comment', 'subtype_id': subtype, 'author_id': author,
        'partner_ids': [(6, 0, [])], 'body': body}])
    call('helpdesk.ticket', 'write', [[379], {'stage_id': 4}])
    assert call('helpdesk.ticket', 'read', [[379]], {'fields': ['stage_id']})[0]['stage_id'][0] == 4
    for name, before in deliveries.items():
        assert set(call(name, 'search', [delivery_domain])) == before
    result = {'ticket': 379, 'note_id': note, 'stage_id': 4, 'notifications_sent': False,
              'commit': next(iter(identities))[0], 'package_sha256': next(iter(identities))[1]}
    (root / 'closure.json').write_text(json.dumps(result, indent=2))
    print('T379_DELIVERY_RECORDED ' + json.dumps(result))


if __name__ == '__main__':
    main()
