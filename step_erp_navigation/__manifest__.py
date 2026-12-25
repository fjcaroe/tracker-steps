{
    "name": "Steps ERP Navigation",
    "summary": "Company-specific industry profiles for the ERP home menu",
    "version": "18.0.1.1.0",
    "license": "LGPL-3",
    "depends": ["web_enterprise"],
    "data": ["views/res_company.xml"],
    "assets": {
        "web.assets_web": [
            "step_erp_navigation/static/src/navigation/groups.js",
            "step_erp_navigation/static/src/navigation/home.js",
            "step_erp_navigation/static/src/navigation/home.xml",
            "step_erp_navigation/static/src/navigation/home.scss",
            "step_erp_navigation/static/src/navigation/navbar.js",
            "step_erp_navigation/static/src/navigation/navbar.xml",
            "step_erp_navigation/static/src/navigation/navbar.scss",
        ],
    },
    "installable": True,
}
