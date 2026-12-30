"""Read the monthly Packing currency selector through a native web session."""
import argparse
import ast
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
    parser.add_argument('environment', choices=('development','cerro','qa-cerro'))
    parser.add_argument('evidence', type=Path)
    parser.add_argument('--company', type=int)
    parser.add_argument('--pricelist', type=int)
    args = parser.parse_args()
    here = Path(__file__).resolve().parent
    target = json.loads((here/'environments.json').read_text())['environments'][args.environment]
    assert subprocess.check_output(['systemctl','is-active',target['service']],text=True).strip() == 'active'
    user = subprocess.check_output(['systemctl','show','-p','User','--value',target['service']],text=True).strip()
    account = pwd.getpwnam(user)
    session_home=Path('/opt/steps-validation') / ('monthly-currency-http-'+args.environment)
    session_home.mkdir(mode=0o750,exist_ok=True)
    os.chown(session_home,0,account.pw_gid)
    stage=session_home / datetime.now(timezone.utc).strftime('http-%Y%m%dT%H%M%SZ')
    stage.mkdir(mode=0o750, parents=True)
    os.chown(stage,0,account.pw_gid)
    secret = stage/'session.json'
    secret.touch(mode=0o600)
    os.chown(secret,account.pw_uid,account.pw_gid)
    profile=(here/'native_business_profile.py').read_text()
    prepare = profile + f'''
import json,sys
from pathlib import Path
from odoo import http
company=env['res.company'].browse({args.company!r}) if {bool(args.company)!r} else None
scoped=scoped_business_environment(env,company=company)
assert env['ir.module.module'].search([('name','=','step_producer_advances')]).latest_version=='18.0.1.2.9'
menus=scoped['ir.ui.menu'].browse(list(scoped['ir.ui.menu']._visible_menu_ids()))
menu=menus.filtered(lambda m:m.action and m.action._name=='ir.actions.act_window' and m.action.res_model=='step.packing.monthly.fruit.bill')[:1]
price=scoped.ref('step_producer_advances.menu_monthly_producer_pricelists')
assert menu and price in menus
session=http.root.session_store.new()
session.update({{'db':env.cr.dbname,'uid':scoped.uid,'login':scoped.user.login,
 'context':dict(scoped.user.context_get(),allowed_company_ids=scoped.company.ids),
 'session_token':scoped.user._compute_session_token(session.sid)}})
Path({str(secret)!r}).write_text(json.dumps({{'id':session.sid,'uid':scoped.uid,'company':scoped.company.id,
 'menu':menu.id,'action':menu.action.id,'price_menu':price.id,'price_action':price.action.id,
 'currencies':[scoped.ref('base.CLP').id,scoped.ref('base.USD').id]}}))
http.root.session_store.save(session)
env.cr.rollback()
'''
    revoke = f'''
import json
from pathlib import Path
from odoo import http
file=Path({str(secret)!r})
if file.stat().st_size:
 session=http.root.session_store.get(json.loads(file.read_text())['id'])
 if session.get('db')==env.cr.dbname:http.root.session_store.delete(session)
env.cr.rollback()
'''
    binary=Path('/opt/odoo18/odoo-bin')
    try:
        odoo(target['config'],target['database'],user,binary,stage/'session-create.log',prepare)
        session=json.loads(secret.read_text())
        cookie=f"session_id={session['id']}; cids={session['company']}"
        def request(route,params=None):
            headers={'Cookie':cookie,'Accept':'application/json'}
            data=None
            if params is not None:
                headers['Content-Type']='application/json'
                data=json.dumps({'jsonrpc':'2.0','method':'call','params':params,'id':1}).encode()
            with urllib.request.urlopen(urllib.request.Request(target['url']+route,data,headers),timeout=60) as response:
                result=json.load(response)
            assert 'error' not in result,result.get('error',{}).get('message')
            return result.get('result',result)
        info=request('/web/session/get_session_info',{})
        assert info['uid']==session['uid'] and info['db']==target['database']
        context=dict(info['user_context'],allowed_company_ids=[session['company']])
        menus=request('/web/webclient/load_menus/monthly-price-currencies')
        assert all(str(session[key]) in menus for key in ('menu','price_menu'))
        action=request('/web/action/load',{'action_id':session['action'],'additional_context':context})
        def call(model,method,values,options):
            return request('/web/dataset/call_kw/'+model+'/'+method,{'model':model,'method':method,
                'args':values,'kwargs':dict(options,context=context)})
        views=call(action['res_model'],'get_views',[],{'views':action['views'],'options':{'action_id':action['id']}})
        form=ElementTree.fromstring(views['views']['form']['arch'])
        node=form.find(".//field[@name='step_monthly_pricelist_id']")
        assert node is not None and form.find(".//button[@name='action_prepare_bills']") is not None
        metadata=call(action['res_model'],'fields_get',[['step_monthly_pricelist_id']],{'attributes':['string']})
        label=node.get('string') or metadata['step_monthly_pricelist_id']['string']
        assert 'USD' not in label.upper(), 'The served selector must have a currency-neutral label'
        class Company(ast.NodeTransformer):
            def visit_Name(self,node):
                assert node.id=='company_id'
                return ast.copy_location(ast.Constant(session['company']),node)
        selector=ast.literal_eval(Company().visit(ast.parse(node.get('domain'),mode='eval')))
        currency=[term for term in selector if isinstance(term,(list,tuple)) and term[0]=='currency_id']
        assert len(currency)==1 and currency[0][1]=='in' and set(currency[0][2])==set(session['currencies'])
        prices=request('/web/action/load',{'action_id':session['price_action'],'additional_context':context})
        price_domain=ast.literal_eval(prices['domain'])
        available=call('product.pricelist','search_read',[selector],{'fields':['currency_id'],'limit':500})
        if args.pricelist:
            expected=call('product.pricelist','search_read',[selector+[('id','=',args.pricelist)]],{'fields':['currency_id']})
            assert len(expected)==1 and expected[0]['currency_id'][0]==session['currencies'][0]
        for row in available[:20]:
            result=call('product.pricelist','name_search',[],{'args':selector+[('id','=',row['id'])]})
            assert row['id'] in dict(result)
            assert call('product.pricelist','search_count',[price_domain+[('id','=',row['id'])]],{})==1
        proof={'environment':args.environment,'version':'18.0.1.2.9','menu':session['menu'],'form':True,
               'currencies':['CLP','USD'],'existing_lists':len(available),'reported_list_visible':bool(args.pricelist),
               'business_writes':False}
        (stage/'proof.json').write_text(json.dumps(proof))
        (args.evidence/('http-'+args.environment+'-proof.json')).write_text(json.dumps(proof))
        print('MONTHLY_PRICE_CURRENCIES_HTTP_OK',json.dumps(proof))
    finally:
        try:
            odoo(target['config'],target['database'],user,binary,stage/'session-revoke.log',revoke)
        finally:
            secret.unlink(missing_ok=True)


if __name__=='__main__':main()
