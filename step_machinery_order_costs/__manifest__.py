{
    'name': 'Steps - Costos de maquinaria por OT',
    'version': '18.0.1.0.0',
    'license': 'LGPL-3',
    'depends': [
        'step_bpa_irrigation', 'step_cosecha_operations', 'step_activities_company',
        'step_packing_operations', 'step_harvest_container_control',
    ],
    'data': ['views/orders.xml'],
    'installable': True,
}
