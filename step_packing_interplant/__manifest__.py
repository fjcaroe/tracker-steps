{'name': 'Steps - Despacho y recepciÃ³n interplanta', 'version': '18.0.1.0.12',
 'license': 'AGPL-3', 'depends': ['step_packing_ticket_revision', 'step_packing_holding',
 'step_packing_tag_company', 'step_agriculture_multicompany'],
 'data': ['packing_list_security.xml', 'views.xml', 'shipment_views.xml', 'packing_list_views.xml', 'dispatch_excel_views.xml'],
 'external_dependencies': {'python': ['openpyxl']},
 'post_init_hook': 'post_init_hook', 'installable': True}
