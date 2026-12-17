from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {"active_test": False})
    category = env["product.category"].search([("complete_name", "=", "Maquila / Servicio maquila")])
    if len(category) == 1 and env["mrp.production"].search_count([
        ("company_id.step_nursery_company", "=", True), ("product_id.categ_id", "=", category.id),
    ], limit=1):
        category.step_nursery_maquila = True
