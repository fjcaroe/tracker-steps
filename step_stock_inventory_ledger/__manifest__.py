{
    "name": "Steps - Libro de Existencias",
    "summary": "Histórico de cantidades y valoración nativa de inventario",
    "version": "18.0.1.1.1",
    "category": "Inventory/Inventory",
    "license": "LGPL-3",
    "depends": ["stock_account"],
    "external_dependencies": {"python": ["xlsxwriter"]},
    "data": ["security/ir.model.access.csv", "views/ledger.xml", "report/ledger.xml"],
    "installable": True,
}
