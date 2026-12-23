"""Run inside an isolated Community Odoo shell. Roll back all attempted writes."""
from odoo.exceptions import AccessError, UserError


def check(env):
    assert env.cr.dbname == 'qa_community'
    assert env['ir.config_parameter'].sudo().get_param('database.is_neutralized') == 'true'
    env.cr.execute('SHOW listen_addresses')
    assert not env.cr.fetchone()[0]
    env.cr.execute('SELECT id FROM product_pricelist WHERE step_advance_price AND active')
    prices = {row[0] for row in env.cr.fetchall()}
    assert prices
    env.cr.execute('SELECT pricelist_id, company_id FROM step_advance_pricelist_company_rel')
    allowed = set(env.cr.fetchall())
    contexts = exposed = excluded = 0
    try:
        for user in env['res.users'].search([('active', '=', True), ('share', '=', False)]):
            if user.id == 1:
                continue
            for company in user.company_ids:
                obj = env['product.pricelist'].with_user(user).with_context(allowed_company_ids=[company.id])
                for model, field in [('product.pricelist', 'id'), ('product.pricelist.item', 'pricelist_id')]:
                    records = obj.env[model]
                    if not records.has_access('read'):
                        continue
                    visible = records.search([(field, 'in', list(prices))])
                    found = set(visible.ids if field == 'id' else visible.pricelist_id.ids)
                    assert all((key, company.id) in allowed for key in found)
                    contexts += 1
                    excluded += sum((key, company.id) not in allowed for key in prices)
                    exposed += len(found)
        assert exposed and excluded
        price = env['product.pricelist'].browse(min(prices))
        item = env['product.pricelist.item'].search([('pricelist_id', 'in', list(prices))], limit=1)
        assert item
        blocked = 0
        for operation in (lambda: price.write({'active': False}), lambda: price.unlink(),
                          lambda: item.write({'fixed_price': 123}), lambda: item.unlink(),
                          lambda: price.with_context(default_step_advance_price=True).create({'name': 'QA'})):
            try:
                with env.cr.savepoint():
                    operation()
            except (AccessError, UserError) as error:
                assert 'solo para consulta' in str(error)
                blocked += 1
            else:
                raise AssertionError('A protected write succeeded')
        return dict(contexts=contexts, visible=exposed, outside_company=excluded, denied_writes=blocked)
    finally:
        env.cr.rollback()


if __name__ == '__main__':
    print('QA_PRICE_SCOPE', check(env))
