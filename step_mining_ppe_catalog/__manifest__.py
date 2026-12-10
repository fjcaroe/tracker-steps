{
    "name": "Steps - EPP por cargo y labor",
    "version": "18.0.1.0.0",
    "license": "LGPL-3",
    "depends": ["step_hr", "step_labor_protection", "step_machinery", "stock"],
    "data": [
        "security/rules.xml",
        "security/ir.model.access.csv",
        "views/catalog.xml",
    ],
    "pre_init_hook": "pre_init_hook",
    "installable": True,
}
