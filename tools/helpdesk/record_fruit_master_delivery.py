"""Record and close fruit-master tickets only with matching three-target proofs."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import xmlrpc.client


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('evidence', type=Path)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    root = args.evidence.resolve()
    assert not root.is_relative_to(Path(__file__).resolve().parents[2])
    release = json.loads((root / 'release.json').read_text())
    assert release['versions'] == {'step_packing_fruit_masters': '18.0.1.0.0'}
    native = json.loads((root / 'native-groups.json').read_text())
    assert set(native) == {'development', 'cerro', 'qa-cerro'}
    assert {p['version'] for p in native.values()} == {'18.0.1.1.0'}
    assert len({json.dumps(p['files'], sort_keys=True) for p in native.values()}) == 1
    identity = None
    for target in ('development', 'cerro', 'qa-cerro'):
        qa = json.loads((root / (target + '-qa.json')).read_text())
        deployment = json.loads((root / (target + '-deployment.json')).read_text())
        live = json.loads((root / (target + '-live-review.json')).read_text())
        assert qa['commit'] == deployment['commit'] == live['backend_commit'] == release['commit']
        assert qa['release_sha256'] == deployment['sha256']
        assert qa['environment'] == target and qa['business_preserved']
        assert live['version'] == '18.0.1.0.0' and live['no_business_writes'] and not live['errors']
        assert live['user'] > 1
        assert {f['kind'] for f in live['forms'] if f['checked']} == {'color', 'caliber', 'group', 'color-group'}
        counts = re.findall(r'0 failed, 0 error\(s\) of (\d+) tests when loading database',
                            (root / (target + '-qa.log')).read_text())
        assert counts and int(counts[-1]) >= 7
        assert 'MANAGEMENT_REGISTRY_OK' in (root / (target + '-live-verification.log')).read_text()
        current = qa['commit'], qa['release_sha256']
        assert identity is None or current == identity
        identity = current
    pair = json.loads((root / 'pair.json').read_text())
    assert pair['cerro']['step_packing_fruit_masters']['sha256'] == pair['qa-cerro']['step_packing_fruit_masters']['sha256']
    isolation = (root / 'isolation.log').read_text()
    assert all(marker in isolation for marker in (
        'CUSTOMER_QA_VERIFY_OK', 'CUSTOMER_QA_EGRESS_BLOCKED', 'CUSTOMER_QA_SOURCE_DB_DENIED'))
    config = json.loads((Path.home() / '.odoo/helpdesk_api.json').read_text(encoding='utf-8-sig'))
    url = 'https://soporte.stepsapp.cl'
    uid = xmlrpc.client.ServerProxy(url + '/xmlrpc/2/common').authenticate(
        config['db'], config['username'], config['api_key'], {})
    assert uid
    rpc = xmlrpc.client.ServerProxy(url + '/xmlrpc/2/object')
    context = {'tracking_disable': True, 'mail_notrack': True, 'mail_create_nosubscribe': True,
        'mail_auto_subscribe_no_notify': True, 'mail_notify_force_send': False}

    def call(model, method, values, **kwargs):
        return rpc.execute_kw(config['db'], uid, config['api_key'], model, method, values,
                              {'context': context, **kwargs})

    model = call('ir.model', 'search', [[('model', '=', 'helpdesk.ticket')]])
    assert not call('base.automation', 'search_count', [[('model_id', 'in', model), ('active', '=', True)]])
    note = call('ir.model.data', 'search_read', [[('module', '=', 'mail'), ('name', '=', 'mt_note')]],
                fields=['res_id'])[0]['res_id']
    author = call('res.users', 'read', [[uid]], fields=['partner_id'])[0]['partner_id'][0]
    texts = {
        247: '<p><strong>T247 — Colores actualizado y verificado.</strong> Disponible en Desarrollo, Cerro El Plomo y QA-Cerro. Código se muestra como Código RGB, conservando los valores existentes. Cada color permite seleccionar una o varias especies y asociar un grupo de color del catálogo configurable.</p><p>Los grupos se administran en Configuraciones → Fruta → Grupos de color de Packing y Exportaciones. Se conservan las empresas y sucursales y los permisos actuales. No se clasificaron ni reemplazaron colores históricos.</p>',
        248: '<p><strong>T248 — Maestro propio comprobado.</strong> Según la aclaración del solicitante en este chat, se revisó si el maestro requería salir de Studio. El acceso de Packing ya utiliza código propio: conserva nombre, empresa, etiquetas, especie, rango de calibre y rango de peso.</p><p>Se probó la creación y modificación en copias frescas de Desarrollo, Cerro El Plomo y QA-Cerro, y se abrió el menú y formulario reales en los tres destinos con un usuario autorizado. No fue necesario recrear el maestro ni trasladar sus registros. El grupo que clasifica los calibres compartidos conserva también sus relaciones existentes.</p>',
        249: '<p><strong>T249 — Calibres actualizado y verificado.</strong> Disponible en Desarrollo, Cerro El Plomo y QA-Cerro. El maestro permite una o varias especies, rango de medida libre y peso en gramos con tres decimales. Los campos se muestran en lista y formulario.</p><p>Se mantiene el mismo maestro utilizado por Packing, Exportaciones, Productores y Gestión y Costos, con sus identificadores, grupos, empresas y relaciones anteriores. Los nuevos datos son opcionales; no se modificaron registros históricos. Se rechazan pesos negativos o infinitos.</p>',
    }
    reviewed = {247: 10718, 248: 10724, 249: 10728}
    result = []
    for ticket_id, body in texts.items():
        ticket = call('helpdesk.ticket', 'read', [[ticket_id]], fields=['stage_id', 'team_id', 'sla_ids', 'sla_status_ids'])[0]
        assert ticket['stage_id'][0] in (1, 2, 4)
        domain = [('model', '=', 'helpdesk.ticket'), ('res_id', '=', ticket_id)]
        marker = 'FRUIT_MASTER_DELIVERY_' + str(ticket_id) + '_' + release['commit']
        messages = call('mail.message', 'search_read', [domain], fields=['id', 'body', 'message_type', 'attachment_ids'], order='id')
        newer = [m for m in messages if m['id'] > reviewed[ticket_id]
                 and (m['message_type'] in ('comment', 'email') or m['attachment_ids'])]
        assert all(marker in m['body'] for m in newer), 'Read new human replies before closure'
        mail_domain = [('mail_message_id.model', '=', 'helpdesk.ticket'), ('mail_message_id.res_id', '=', ticket_id)]
        notifications = {name: set(call(name, 'search', [mail_domain])) for name in ('mail.notification', 'mail.mail')}
        message_id = next((m['id'] for m in messages if marker in m['body']), None)
        if args.apply:
            if not message_id:
                body += '<p>Pruebas: siete casos funcionales por destino, conservación de registros y revisión de los cuatro accesos en navegador. Paquete idéntico publicado con respaldo y bloqueo compartido. Evidencia técnica conservada en el acta interna.</p>'
                body += '<p>' + marker + '</p>'
                message_id = call('mail.message', 'create', [{'model': 'helpdesk.ticket', 'res_id': ticket_id,
                    'message_type': 'comment', 'subtype_id': note, 'author_id': author,
                    'partner_ids': [(5, 0, 0)], 'body': body}])
            saved = call('mail.message', 'read', [[message_id]], fields=['body', 'notification_ids', 'subtype_id'])[0]
            assert saved['subtype_id'][0] == note and not saved['notification_ids']
            assert '<p>' in saved['body'] and '&lt;p' not in saved['body']
            stage = call('helpdesk.stage', 'read', [[4]], fields=['fold', 'team_ids'])[0]
            assert stage['fold'] and ticket['team_id'][0] in stage['team_ids']
            call('helpdesk.ticket', 'write', [[ticket_id], {'stage_id': 4}])
            assert call('helpdesk.ticket', 'read', [[ticket_id]], fields=['stage_id'])[0]['stage_id'][0] == 4
        assert all(set(call(name, 'search', [mail_domain])) == ids for name, ids in notifications.items())
        result.append({'ticket': ticket_id, 'applied': args.apply, 'message': message_id,
                       'notifications_unchanged': True})
    receipt = {'tickets': result, 'package': identity, 'verified_at': datetime.now(timezone.utc).isoformat()}
    (root / ('ticket-closure.json' if args.apply else 'ticket-closure-plan.json')).write_text(json.dumps(receipt, indent=2))
    print('FRUIT_MASTER_DELIVERY_OK ' + json.dumps(receipt))


if __name__ == '__main__':
    main()
