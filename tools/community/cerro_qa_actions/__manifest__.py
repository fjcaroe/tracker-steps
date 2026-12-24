{
    'name': 'Cerro Community - Ensayo de acciones de QA',
    'version': '18.0.1.0.0',
    'license': 'AGPL-3',
    'author': 'Steps Consulting',
    'depends': ['step_cerro_receipt_form', 'step_cerro_pricelist_scope', 'account_payment',
                'hr_contract', 'step_payroll_contracts', 'purchase'],
    'pre_init_hook': 'preflight',
    'data': ['ir.model.access.csv', 'rules.xml', 'allocation.xml', 'payment.xml',
             'correction.xml', 'reversal.xml', 'views.xml', 'report.xml'],
    'installable': True,
}
