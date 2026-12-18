from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    for cycle in env["step.nursery.cycle"].search([("product_id", "=", False)]):
        products = env["step.nursery.plan"].search([("cycle_id", "=", cycle.id), ("sale_line_id", "!=", False)]).sale_line_id.product_id
        if not products:
            products = env["product.product"].with_company(cycle.company_id).search([
                ("name", "=", cycle.name), ("company_id", "in", [False, cycle.company_id.id]), ("is_storable", "=", True),
            ])
        if len(products) == 1:
            cr.execute("UPDATE step_nursery_cycle SET product_id=%s WHERE id=%s AND product_id IS NULL", (products.id, cycle.id))
