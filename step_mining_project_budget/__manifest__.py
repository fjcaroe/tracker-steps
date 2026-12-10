{
    "name": "Steps - Presupuesto de proyectos mineros",
    "version": "18.0.1.0.0",
    "license": "LGPL-3",
    "category": "Services/Project",
    "depends": ["sale_project", "hr", "fleet", "step_management_costs"],
    "data": [
        "security/ir.model.access.csv",
        "security/budget.xml",
        "views/project.xml",
    ],
    "post_init_hook": "post_init_hook",
}
