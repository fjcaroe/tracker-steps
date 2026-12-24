{
    'name': 'Cerro Community - Ensayo de acciones de QA',
    'version': '18.0.1.0.0',
    'license': 'AGPL-3',
    'author': 'Steps Consulting',
    'depends': ['step_cerro_receipt_form', 'step_cerro_pricelist_scope', 'account',
                'hr_contract', 'purchase'],
    'pre_init_hook': 'preflight',
    'data': ['ir.model.access.csv', 'rules.xml',
             'correction.xml', 'reversal.xml', 'views.xml', 'report.xml'],
    'installable': True,
}
