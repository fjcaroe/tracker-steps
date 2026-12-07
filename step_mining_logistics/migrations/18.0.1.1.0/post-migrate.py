from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    env["stock.picking.type"].search([
        ("sequence_code", "=", "CUA"),
        ("code", "=", "incoming"),
        ("warehouse_id.name", "=", "Bodega piloto"),
        ("company_id.name", "=", "Prototipo minero T288"),
        ("default_location_dest_id.name", "=", "Cuarentena"),
        ("default_location_dest_id.usage", "=", "internal"),
    ]).write({"mining_quarantine_receipt": True})
