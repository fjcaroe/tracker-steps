{
    'name': 'Steps - Anticipos de fruta a productores',
    'version': '18.0.1.2.4',
    'license': 'LGPL-3',
    'depends': ['step_packing_fruit_proforma', 'step_producer_daily_estimate', 'step_hr'],
    'data': ['security.xml', 'ir.model.access.csv', 'sequence.xml',
             'pricelist_views.xml', 'activity_pricelist_views.xml', 'report.xml', 'views.xml', 'monthly_price_views.xml'],
    'installable': True,
}
