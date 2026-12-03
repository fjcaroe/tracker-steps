{
    'name': 'Steps - Operación de cosecha contratista',
    'version': '18.0.1.3.7',
    'license': 'LGPL-3',
    'depends': ['step_cosecha_planning', 'step_packing', 'step_machinery'],
    'data': ['security/ir.model.access.csv', 'views/operations.xml', 'views/harvest_tariffs.xml', 'views/dashboard_settings.xml',
             'views/harvest_costing.xml', 'views/harvest_report.xml', 'views/activity_costs.xml',
             'views/machinery_costs.xml'],
    'assets': {'web.assets_backend': [
        'step_cosecha_operations/static/src/scss/tariffs.scss',
        'step_cosecha_operations/static/src/js/dashboard.js',
        'step_cosecha_operations/static/src/js/harvest_report_graph.js',
        'step_cosecha_operations/static/src/xml/dashboard.xml',
        'step_cosecha_operations/static/src/scss/dashboard.scss',
    ]},
    'post_init_hook': 'post_init_hook',
    'installable': True,
}
