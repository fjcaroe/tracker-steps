"""Record T394/T395 internally after all destinations and SyS cases passed."""
import argparse
import html
import json
from pathlib import Path
import xmlrpc.client


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('proof', type=Path)
    args = parser.parse_args()
    proof = json.loads(args.proof.read_text())
    assert set(proof['environments']) == {'sys', 'development', 'cerro', 'qa-cerro'}
    for name, evidence in proof['environments'].items():
        assert evidence['qa'] and evidence['deployed'] and evidence['http']
        assert evidence['commit'] == proof['commit']
    assert proof['sys_cases_applied'] and proof['sys_first']
    c = json.loads((Path.home() / '.odoo/helpdesk_api.json').read_text(encoding='utf-8-sig'))
    url = 'https://soporte.stepsapp.cl'
    uid = xmlrpc.client.ServerProxy(url + '/xmlrpc/2/common').authenticate(c['db'], c['username'], c['api_key'], {})
    assert uid
    rpc = xmlrpc.client.ServerProxy(url + '/xmlrpc/2/object')
    context = {'tracking_disable':True, 'mail_notrack':True, 'mail_create_nosubscribe':True,
               'mail_notify_force_send':False, 'mail_auto_subscribe_no_notify':True}
    def call(model, method, values, options=None):
        return rpc.execute_kw(c['db'], uid, c['api_key'], model, method, values,
                              dict({'context':context}, **(options or {})))
    fields = call('mail.message', 'fields_get', [], {'attributes':['type']})
    subtype = call('ir.model.data', 'search_read', [[('module','=','mail'), ('name','=','mt_note')]],
                   {'fields':['res_id']})[0]['res_id']
    author = call('res.users', 'read', [[uid]], {'fields':['partner_id']})[0]['partner_id'][0]
    descriptions = {
        394: 'Al calcular la hoja, el sistema actualiza los días desde la asistencia vigente. '
             'El permiso retirado ya no permanece descontado. En los recibos reportados de SyS '
             'se recuperaron los 30 días de sueldo, conservando los otros conceptos de entrada.',
        395: 'Al calcular la hoja, el sistema incorpora la inasistencia aprobada aunque se haya '
             'registrado después del término del contrato. Los recibos reportados en SyS '
             'quedaron con cero días y cero sueldo a pagar para el único día de contrato ausente.',
    }
    for ticket, text in descriptions.items():
        current = call('helpdesk.ticket', 'read', [[ticket]], {'fields':['stage_id']})[0]
        assert current['stage_id'][0] not in (4, 5)
        domain = [('model','=','helpdesk.ticket'), ('res_id','=',ticket),
                  ('id','>',proof['reviewed_messages'][str(ticket)])]
        names = ['id','message_type','attachment_ids'] + (['step_wa_inbound'] if 'step_wa_inbound' in fields else [])
        recent = call('mail.message', 'search_read', [domain], {'fields':names})
        assert not [m for m in recent if m['message_type'] in ('comment','email') or m['attachment_ids'] or m.get('step_wa_inbound')], 'Read new human responses first'
        related = [('mail_message_id.model','=','helpdesk.ticket'), ('mail_message_id.res_id','=',ticket)]
        deliveries = {name:set(call(name, 'search', [related])) for name in ('mail.notification','mail.mail')}
        body = text + ' Se publicó primero en SyS por la urgencia del pago, y luego en Desarrollo, '
        body += 'Cerro El Plomo y su copia de capacitación. Probado previamente en copias, con respaldo, '
        body += 'menú y formulario comprobados. Repetir el cálculo mantiene el resultado. '
        body += 'Las liquidaciones pagadas o confirmadas conservan su protección.'
        note = call('mail.message', 'create', [{'model':'helpdesk.ticket','res_id':ticket,
            'message_type':'comment','subtype_id':subtype,'author_id':author,
            'partner_ids':[(6,0,[])],'body':'<p>'+html.escape(body)+'</p>'}])
        call('helpdesk.ticket', 'write', [[ticket], {'stage_id':4}])
        assert call('helpdesk.ticket', 'read', [[ticket]], {'fields':['stage_id']})[0]['stage_id'][0] == 4
        for model, original in deliveries.items():
            assert set(call(model, 'search', [related])) == original, 'Unexpected notification'
            assert not call(model, 'search_count', [[('mail_message_id','=',note)]])
        print('PAYROLL_TICKET_RESOLVED', ticket, 'internal_note=' + str(note), 'NO_NOTIFICATIONS_OK')


if __name__ == '__main__':
    main()
