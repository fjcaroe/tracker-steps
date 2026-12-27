"""Check the installed recipient selector with an existing Packing operator."""
import json
from pathlib import Path

from lxml import etree
from odoo.addons import step_packing_interplant
from odoo.tools.safe_eval import safe_eval

from native_business_profile import scoped_business_environment


name = 'step_packing_interplant'
module = env['ir.module.module'].search([('name', '=', name), ('state', '=', 'installed')])
assert module.latest_version == EXPECTED[name]
assert Path(step_packing_interplant.__file__).resolve().parent == Path(ROOT) / name
scoped = scoped_business_environment(env)
menu = scoped.ref('step_packing_dispatch.dispatch_menu')
assert menu.id in scoped['ir.ui.menu']._visible_menu_ids()
assert menu.action.res_model == 'step.dispatch.guide'
guides = scoped[menu.action.res_model]
arch = etree.fromstring(guides.get_view(view_type='form')['arch'])
expression, = arch.xpath('//sheet//field[@name="partner_id"]/@domain')
guide = guides.new({'company_id': scoped.company.id, 'dispatch_type_id': False})
assert not guide.step_recipient_domain
assert safe_eval(expression, {'step_recipient_domain': False}) == []
customer_filter = [('customer_rank', '>', 0)]
assert safe_eval(expression, {'step_recipient_domain': customer_filter}) == customer_filter
partners = scoped['res.partner']
assert partners.name_search('', args=safe_eval(expression, {'step_recipient_domain': False}), limit=1)
excel_menu = scoped.ref('step_packing_interplant.dispatch_excel_menu')
assert excel_menu.id in scoped['ir.ui.menu']._visible_menu_ids()
assert excel_menu.action.res_model == 'step.packing.dispatch.excel'
excel_view = etree.fromstring(scoped[excel_menu.action.res_model].get_view(view_type='form')['arch'])
assert excel_view.xpath("//field[@name='file']")
assert excel_view.xpath("//button[@name='action_preview']")
assert excel_view.xpath("//button[@name='action_import']")
env.cr.rollback()
print('MANAGEMENT_REGISTRY_OK ' + json.dumps({'version': module.latest_version, 'packing_menu': True,
    'excel_import_form': True, 'recipient_lookup': True, 'existing_filter_preserved': True}))
