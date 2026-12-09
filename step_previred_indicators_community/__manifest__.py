{
    "name": "Steps - Indicadores Previred para Community",
    "summary": "Maestro mensual de tasas y topes para el costo de cargos sin motor de nómina",
    "version": "18.0.1.0.0",
    "category": "Human Resources",
    "depends": ["step_hr"],
    "data": ["security/ir.model.access.csv", "views/parameters.xml", "data/previred.xml"],
    "pre_init_hook": "pre_init_hook",
    "license": "LGPL-3",
}
