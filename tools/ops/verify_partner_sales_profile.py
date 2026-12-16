"""Open the native customer and vendor forms and exercise the sales profile in a copy."""
from lxml import etree
from odoo import Command
from odoo.tools.safe_eval import safe_eval


def verify_partner_sales_profile():
    module = env['ir.module.module'].search([('name', '=', 'step_partner_sales_profile')])
    assert module.state == 'installed' and module.latest_version == '18.0.1.0.0'
    groups = ('sales_team.group_sale_salesman', 'purchase.group_purchase_user')
    reviewers = env.ref(groups[0]).users & env.ref(groups[1]).users
    reviewer = reviewers.filtered(lambda user: user.id > 1 and user.active and not user.share)[:1]
    assert reviewer
    company = reviewer.company_id
    operator = env(user=reviewer.id, su=False, context=dict(env.context, allowed_company_ids=company.ids))
    partners = operator['res.partner']
    arch = etree.fromstring(partners.get_view(view_type='form')['arch'])
    assert arch.xpath("//page[@name='step_customer_products']//field[@name='step_top_sale_products']")
    menus = operator['ir.ui.menu']
    visible = menus.search([('id', 'in', list(menus._visible_menu_ids())), ('action', '!=', False)])
    for role, action, rank in (
        ('customer', 'account.res_partner_action_customer', 'customer_rank'),
        ('supplier', 'account.res_partner_action_supplier', 'supplier_rank'),
    ):
        action = operator.ref(action)
        assert visible.filtered(lambda menu: menu.action == action), role
        assert safe_eval(action.context)['search_default_' + role] == 1
        assert arch.xpath("//button[@name=$name]", name='action_step_mark_' + role)
        partners.search([(rank, '>', 0)], limit=1).read(['display_name'])
    if not EXERCISE:
        partners.search([('customer_rank', '>', 0)], limit=1).read(['step_top_sale_products'])
        return
    partner = env['res.partner'].create({'name': 'QA Partner Sales Profile', 'company_id': company.id})
    tested_partner = partners.browse(partner.id)
    assert not tested_partner.customer_rank and not tested_partner.supplier_rank
    tested_partner.action_step_mark_customer()
    tested_partner.action_step_mark_customer()
    tested_partner.action_step_mark_supplier()
    assert tested_partner.customer_rank == tested_partner.supplier_rank == 1
    products = env['product.product'].create([
        {'name': f'QA Profile {number:02}', 'type': 'service', 'list_price': number}
        for number in range(1, 8)
    ])
    order = env['sale.order'].with_company(company).create({
        'partner_id': partner.id, 'company_id': company.id, 'user_id': reviewer.id,
        'order_line': [Command.create({'product_id': product.id, 'price_unit': product.list_price})
                       for product in products],
    })
    order.action_confirm()
    env.flush_all()
    html = tested_partner.step_top_sale_products
    assert html.count('<tr>') == 6
    assert all(f'QA Profile {number:02}' in html for number in range(3, 8))
    assert 'QA Profile 01' not in html and 'QA Profile 02' not in html
    assert html.index('QA Profile 07') < html.index('QA Profile 06')


try:
    verify_partner_sales_profile()
finally:
    env.cr.rollback()
print('PARTNER_SALES_PROFILE_OK')
