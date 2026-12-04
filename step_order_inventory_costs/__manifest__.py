{
    'name': 'Steps - Consumos de inventario por OT',
    'version': '18.0.1.0.0',
    'license': 'AGPL-3',
    'depends': ['stock_analytic', 'step_bpa_inventory', 'step_activities_company', 'step_cosecha_operations'],
    'data': ['views/orders.xml'],
    'pre_init_hook': 'pre_init_hook',
    'post_init_hook': 'post_init_hook',
    'installable': True,
}
