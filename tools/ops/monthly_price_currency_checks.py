"""Inspect the effective monthly Packing selector as the existing business user."""
from lxml import etree
from odoo.tools.safe_eval import safe_eval


def verify_monthly_currency_ui(business):
    menu = business.ref('step_producer_advances.menu_monthly_producer_pricelists')
    assert menu.id in business['ir.ui.menu']._visible_menu_ids()
    action = menu.action._get_action_dict()
    domain = safe_eval(action['domain'])
    monthly = business['step.packing.monthly.fruit.bill']
    view = business.ref('step_packing_operations.view_monthly_fruit_bill')
    form = etree.fromstring(monthly.get_view(view.id, 'form')['arch'])
    node, = form.xpath("//field[@name='step_monthly_pricelist_id']")
    selector = safe_eval(node.get('domain'), {'company_id':business.company.id})
    currencies = {business.ref('base.CLP').id, business.ref('base.USD').id}
    for current in (domain, selector):
        filters = [term for term in current if isinstance(term, (tuple, list)) and term[0] == 'currency_id']
        assert len(filters) == 1 and filters[0][1] == 'in' and set(filters[0][2]) == currencies
    assert monthly.fields_get(['step_monthly_pricelist_id'])['step_monthly_pricelist_id']['string'] == 'Lista de precios'
    lists = business['product.pricelist']
    available = {}
    for code in ('CLP', 'USD'):
        currency = business.ref('base.' + code)
        values = lists.search(selector + [('currency_id','=',currency.id)])
        available[code] = len(values)
        if values:
            selected = values[:1]
            assert selected in lists.search(domain)
            assert selected.id in dict(lists.name_search(args=selector + [('id','=',selected.id)]))
    return {'menu':menu.id,'action':action['id'],'currencies':['CLP','USD'],
            'effective_selector':True,'existing_lists':available,'business_writes':False}
