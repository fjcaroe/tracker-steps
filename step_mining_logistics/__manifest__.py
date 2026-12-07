{
    "name": "Logística minera",
    "version": "18.0.1.3.0",
    "category": "Inventory/Inventory",
    "license": "LGPL-3",
    "depends": ["purchase_stock", "maintenance"],
    "data": ["views/stock_picking.xml", "views/mining_workspace.xml"],
    "assets": {
        "web.assets_backend": [
            "step_mining_logistics/static/src/workspace.js",
            "step_mining_logistics/static/src/workspace.xml",
            "step_mining_logistics/static/src/workspace.scss",
            "step_mining_logistics/static/src/site_tools.js",
            "step_mining_logistics/static/src/site_tools.xml",
            "step_mining_logistics/static/src/site_tools.scss",
        ],
    },
    "installable": True,
}
