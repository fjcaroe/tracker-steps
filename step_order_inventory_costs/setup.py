from odoo import _
from odoo.exceptions import UserError


TYPES = (
    ('CON-AGR', 'Consumo agrícola'),
    ('CON-MQ', 'Consumo maquinaria'),
    ('CON-COS', 'Consumo Cosecha'),
)


def pre_init_hook(env):
    env.cr.execute('''
        CREATE TEMP TABLE order_inventory_harvest_audit ON COMMIT DROP AS
        SELECT id, write_uid, write_date FROM step_cosecha_registry
    ''')


def post_init_hook(env):
    # Initializing the stored cost runs the harvest computes on existing rows.
    # Keep the original authorship and timestamps of these unchanged orders.
    env.flush_all()
    env.cr.execute('''
        UPDATE step_cosecha_registry AS harvest
           SET write_uid = audit.write_uid, write_date = audit.write_date
          FROM order_inventory_harvest_audit AS audit
         WHERE harvest.id = audit.id
           AND (harvest.write_uid, harvest.write_date)
               IS DISTINCT FROM (audit.write_uid, audit.write_date)
    ''')
    env['step.cosecha.registry'].invalidate_model(['write_uid', 'write_date'], flush=False)


def configure_consumption_types(env):
    # The existing BPA operation identifies the agricultural company and its
    # warehouse. Development uses its existing default warehouse and MQCONS.
    picking_types = env['stock.picking.type']
    bpa = picking_types.search([('sequence_code', '=', 'BPACONS'), ('code', '=', 'internal')])
    for operation in bpa:
        company = operation.company_id
        warehouse = operation.warehouse_id or env['stock.warehouse'].search([
            ('company_id', '=', company.id), ('code', 'in', ['BGEN', 'WH']),
        ], limit=2)
        if len(warehouse) != 1:
            raise UserError(_('Configure la bodega general de %s antes de habilitar consumos por OT.') % company.name)
        specialized = operation.default_location_dest_id | picking_types.search([
            ('company_id', '=', company.id), ('sequence_code', '=', 'MQCONS'),
        ]).default_location_dest_id
        destination = env['stock.location'].search([
            ('company_id', '=', company.id), ('usage', '=', 'production'),
            ('location_id', '=', env.ref('stock.stock_location_locations_virtual').id),
            ('id', 'not in', specialized.ids),
        ], limit=2)
        if len(destination) != 1:
            raise UserError(_('Seleccione una ubicación general de producción de %s.') % company.name)
        for code, name in TYPES:
            codes = [code, 'MQCONS'] if code == 'CON-MQ' else [code]
            matched = picking_types.search([
                ('company_id', '=', company.id), ('code', '=', 'internal'), ('sequence_code', 'in', codes),
            ], limit=2)
            if len(matched) > 1:
                raise UserError(_('Hay más de un tipo de operación para %s en %s.') % (name, company.name))
            if not matched:
                picking_types.create({
                    'name': name, 'sequence_code': code, 'code': 'internal',
                    'company_id': company.id, 'warehouse_id': warehouse.id,
                    'default_location_src_id': warehouse.lot_stock_id.id,
                    'default_location_dest_id': destination.id,
                })
            elif matched.default_location_dest_id.usage == 'internal':
                matched.default_location_dest_id = destination
