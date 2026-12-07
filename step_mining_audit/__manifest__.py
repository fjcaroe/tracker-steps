{
    "name": "Auditoría de bodega minera",
    "version": "18.0.1.0.0",
    "category": "Inventory/Inventory",
    "license": "LGPL-3",
    "depends": ["stock", "mail"],
    "data": [
        "security/audit.xml", "security/ir.model.access.csv", "data/checklist.xml",
        "views/audit.xml", "report/audit_report.xml",
    ],
    "application": True,
    "installable": True,
}
