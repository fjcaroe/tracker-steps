"""Record the verified T396 currency correction without sending messages."""
import argparse
import html
import json
from pathlib import Path
import xmlrpc.client


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('proof',type=Path)
    args=parser.parse_args()
    proof=json.loads(args.proof.read_text())
    assert set(proof['environments'])=={'development','cerro','qa-cerro'}
    for result in proof['environments'].values():
        assert result['qa'] and result['deployed'] and result['http']
        assert result['commit']==proof['commit']
    assert proof['reported_list_visible'] and proof['cerro_pair'] and proof['copy_invoice_flow']
    config=json.loads((Path.home()/'.odoo/helpdesk_api.json').read_text(encoding='utf-8-sig'))
    url='https://soporte.stepsapp.cl'
    uid=xmlrpc.client.ServerProxy(url+'/xmlrpc/2/common').authenticate(config['db'],config['username'],config['api_key'],{})
    assert uid
    rpc=xmlrpc.client.ServerProxy(url+'/xmlrpc/2/object')
    context={'tracking_disable':True,'mail_notrack':True,'mail_create_nosubscribe':True,
             'mail_notify_force_send':False,'mail_auto_subscribe_no_notify':True}
    def call(model,method,values,options=None):
        return rpc.execute_kw(config['db'],uid,config['api_key'],model,method,values,
                              dict({'context':context},**(options or {})))
    ticket=call('helpdesk.ticket','read',[[396]],{'fields':['stage_id']})[0]
    assert ticket['stage_id'][0] not in (4,5)
    model=call('ir.model','search',[[('model','=','helpdesk.ticket')]])
    assert not call('base.automation','search_count',[[('model_id','in',model),('active','=',True)]])
    metadata=call('mail.message','fields_get',[],{'attributes':['type']})
    fields=['message_type','attachment_ids']+(['step_wa_inbound'] if 'step_wa_inbound' in metadata else [])
    newer=call('mail.message','search_read',[[('model','=','helpdesk.ticket'),('res_id','=',396),
        ('id','>',proof['reviewed_message'])]],{'fields':fields})
    assert not [m for m in newer if m['message_type'] in ('comment','email') or m['attachment_ids'] or m.get('step_wa_inbound')]
    related=[('mail_message_id.model','=','helpdesk.ticket'),('mail_message_id.res_id','=',396)]
    original={name:set(call(name,'search',[related])) for name in ('mail.notification','mail.mail')}
    subtype=call('ir.model.data','search_read',[[('module','=','mail'),('name','=','mt_note')]],{'fields':['res_id']})[0]['res_id']
    author=call('res.users','read',[[uid]],{'fields':['partner_id']})[0]['partner_id'][0]
    body=('En Packing, Listas de precios productores y Preparar compra mensual de fruta permiten '
          'seleccionar listas en pesos chilenos y dólares. La lista en pesos del caso reportado '
          'ya aparece en el selector de la sucursal indicada. Los precios en pesos conservan su '
          'importe y las listas en dólares mantienen la conversión según la fecha de proforma. '
          'Se conservan las validaciones por calibre y vigencia. Actualice la página y abra '
          'de nuevo Preparar compra mensual para ver el selector actualizado. '
          'Se probaron la preparación, aprobación y factura en borrador en copias privadas, '
          'incluido el reintento. Publicado y verificado en Desarrollo, Cerro El Plomo y su copia '
          'de capacitación, con respaldo. Se conservaron las listas, sus reglas, existencias y '
          'documentos existentes; no se emitieron facturas reales durante esta entrega.')
    note=call('mail.message','create',[{'model':'helpdesk.ticket','res_id':396,'message_type':'comment',
        'subtype_id':subtype,'author_id':author,'partner_ids':[(6,0,[])],'body':'<p>'+html.escape(body)+'</p>'}])
    call('helpdesk.ticket','write',[[396],{'stage_id':4}])
    assert call('helpdesk.ticket','read',[[396]],{'fields':['stage_id']})[0]['stage_id'][0]==4
    for model,ids in original.items():
        assert set(call(model,'search',[related]))==ids
        assert not call(model,'search_count',[[('mail_message_id','=',note)]])
    print('MONTHLY_CURRENCY_TICKET_RESOLVED ticket=396 internal_note='+str(note)+' NO_NOTIFICATIONS_OK')


if __name__=='__main__':main()
