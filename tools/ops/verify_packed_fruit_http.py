"""Verify the active Packing receipt/billing menus and forms through HTTPS."""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import pwd
import subprocess
import urllib.request
from xml.etree import ElementTree

from move_ecoplantas_to_development import odoo


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('environment', choices=('development', 'cerro'))
    parser.add_argument('ticket', type=int, choices=(399, 400))
    parser.add_argument('evidence', type=Path)
    parser.add_argument('--company', type=int)
    parser.add_argument('--record', type=int)
    args = parser.parse_args()
    here = Path(__file__).resolve().parent
    target = json.loads((here/'environments.json').read_text())['environments'][args.environment]
    assert subprocess.check_output(['systemctl','is-active',target['service']], text=True).strip() == 'active'
    user = subprocess.check_output(['systemctl','show','-p','User','--value',target['service']], text=True).strip()
    account = pwd.getpwnam(user)
    version = '18.0.1.4.4' if args.ticket == 399 else '18.0.1.4.5'
    menu_xmlid = ('step_packing_operations.menu_packing_reception_packed' if args.ticket == 399
                  else 'step_packing_fruit_proforma.fruit_proforma_menu')
    model = 'stock.picking' if args.ticket == 399 else 'purchase.order'
    stage = args.evidence / ('http-' + str(args.ticket) + '-' + args.environment + '-' +
                             datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ'))
    stage.mkdir(mode=0o750)
    os.chown(stage, 0, account.pw_gid)
    secret = stage/'session.json'
    secret.touch(mode=0o600)
    os.chown(secret, account.pw_uid, account.pw_gid)
    prepare = (here/'native_business_profile.py').read_text() + f"""
import json
from pathlib import Path
from odoo import http
company = env['res.company'].browse({args.company!r}) if {bool(args.company)!r} else None
if not company:
    if {args.ticket!r} == 399:
        receipts = env['stock.picking'].search([('state','=','done'),('step_fruit_reception_kind','=','packed')],order='id desc')
        company = next((r.company_id for r in receipts if (r.company_id.user_ids & env.ref('stock.group_stock_manager').users)), None)
    else:
        company = env.ref('base.main_company')
assert company
members = (company.user_ids & env.ref('stock.group_stock_manager').users & env.ref('account.group_account_user').users).filtered(
    lambda u: u.id != 1 and u.active and not u.share and (u._step_application_levels() or {{'packing':2}}).get('packing',0)>=2)
assert members
scoped = scoped_existing_user_environment(env,members[:1].id,company)
version = env['ir.module.module'].search([('name','=','step_packing_producer_change')]).latest_version
assert version == {version!r}
menu = scoped.ref({menu_xmlid!r})
assert menu.id in scoped['ir.ui.menu']._visible_menu_ids()
session = http.root.session_store.new()
session.update({{'db':env.cr.dbname,'uid':scoped.uid,'login':scoped.user.login,
    'context':dict(scoped.user.context_get(),allowed_company_ids=scoped.company.ids),
    'session_token':scoped.user._compute_session_token(session.sid)}})
Path({str(secret)!r}).write_text(json.dumps({{'id':session.sid,'uid':scoped.uid,'company':company.id,
   'menu':menu.id,'action':menu.action.id}}))
http.root.session_store.save(session)
env.cr.rollback()
"""
    revoke = f"""
from pathlib import Path
from odoo import http
import json
file = Path({str(secret)!r})
if file.stat().st_size:
    session = http.root.session_store.get(json.loads(file.read_text())['id'])
    if session.get('db') == env.cr.dbname:
        http.root.session_store.delete(session)
env.cr.rollback()
"""
    binary = Path('/opt/odoo18/odoo-bin')
    try:
        odoo(target['config'], target['database'], user, binary, stage/'session-create.log', prepare)
        session = json.loads(secret.read_text())

        def request(route, params=None):
            headers = {'Cookie': f"session_id={session['id']}; cids={session['company']}", 'Accept': 'application/json'}
            data = None
            if params is not None:
                headers['Content-Type'] = 'application/json'
                data = json.dumps({'jsonrpc':'2.0','method':'call','params':params,'id':1}).encode()
            with urllib.request.urlopen(urllib.request.Request(target['url']+route,data,headers),timeout=90) as response:
                result=json.load(response)
            assert 'error' not in result, result.get('error',{}).get('message')
            return result.get('result',result)

        info=request('/web/session/get_session_info',{})
        assert info['db']==target['database'] and info['uid']==session['uid']
        context=dict(info['user_context'],allowed_company_ids=[session['company']])
        menus=request('/web/webclient/load_menus/packed-fruit')
        assert str(session['menu']) in menus
        action=request('/web/action/load',{'action_id':session['action'],'additional_context':context})
        assert action['res_model']==model

        def call(name,method,values,options):
            return request('/web/dataset/call_kw/'+name+'/'+method,{
                'model':name,'method':method,'args':values,'kwargs':dict(options,context=context)})

        views=call(model,'get_views',[],{'views':action['views'],'options':{'action_id':action['id']}})
        form=ElementTree.fromstring(views['views']['form']['arch'])
        button='action_step_cancel_packed_receipt' if args.ticket==399 else 'action_step_update_converted_fruit'
        assert form.find(f".//button[@name='{button}']") is not None
        proof={'environment':args.environment,'ticket':args.ticket,'version':version,'company':session['company'],
               'menu':session['menu'],'form':True}
        if args.record:
            if args.ticket==399:
                records=call(model,'read',[[args.record]],{'fields':['name','state','step_fruit_reversal_id','step_fruit_reversal_reason']})
                assert len(records)==1 and records[0]['state']=='done' and records[0]['step_fruit_reversal_id']
                ret=call(model,'read',[[records[0]['step_fruit_reversal_id'][0]]],{'fields':['name','state','return_id']})
                assert ret[0]['state']=='done' and ret[0]['return_id'][0]==args.record
                proof['record']=records[0]['name']
                proof['return']=ret[0]['name']
            else:
                records=call(model,'read',[[args.record]],{'fields':['name','step_fruit_state','step_has_converted_fruit','step_fruit_receipt_ids','amount_untaxed']})
                assert len(records)==1 and records[0]['step_fruit_state']=='draft' and not records[0]['step_has_converted_fruit']
                proof['record']=records[0]
        (stage/'proof.json').write_text(json.dumps(proof))
        print('PACKED_FRUIT_HTTP_OK '+json.dumps(proof))
    finally:
        try:
            odoo(target['config'],target['database'],user,binary,stage/'session-revoke.log',revoke)
        finally:
            secret.unlink(missing_ok=True)


if __name__=='__main__':
    main()
