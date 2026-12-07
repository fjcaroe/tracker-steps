from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    if version:
        env = api.Environment(cr, SUPERUSER_ID, {'tracking_disable': True})
        env['sale.order']._backfill_export_analytic_accounts()
