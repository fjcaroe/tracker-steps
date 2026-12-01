{
    'name': 'Steps - Tipos de cambio Banco Central de Chile',
    'version': '18.0.1.0.0',
    'license': 'LGPL-3',
    'depends': ['currency_rate_live'],
    'post_init_hook': 'schedule_after_publication',
    'installable': True,
}
