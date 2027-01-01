{
    'name': 'Steps - OP semanales del presupuesto',
    'version': '18.0.1.0.0',
    'license': 'LGPL-3',
    'depends': ['step_budget_design', 'step_activities_company', 'step_bpa_irrigation',
                'step_machinery', 'stock', 'account'],
    'data': ['data/sequence.xml', 'views/planning.xml', 'views/operations.xml'],
    'installable': True,
}
