{
    "name": "Steps - Causal de finiquito en contratos",
    "version": "18.0.1.0.0",
    "category": "Human Resources/Payroll",
    "summary": "Registra la causal del contrato al pasarlo a Vencido",
    "author": "Steps Consulting",
    "license": "LGPL-3",
    "depends": ["step_hr_contract_lifecycle", "l10n_cl_simpledigital_payroll"],
    "data": [
        "security/ir.model.access.csv",
        "security/contract_cause_rules.xml",
        "views/hr_contract_views.xml",
    ],
    "installable": True,
}
