{
    "name": "Operaciones de personal y transporte minero",
    "version": "18.0.1.0.0",
    "category": "Operations",
    "license": "LGPL-3",
    "depends": [
        "step_mining_logistics", "step_labor_protection", "step_machinery",
        "step_dispatch_guide",
    ],
    "data": ["views/ppe.xml", "views/menus.xml"],
    "assets": {
        "web.assets_backend": ["step_mining_operations/static/src/labor_dashboard.xml"],
    },
    "installable": True,
}
