from odoo.tests.common import TransactionCase, tagged
from odoo.tools.safe_eval import safe_eval


@tagged('post_install', '-at_install')
class TestManagementMenu(TransactionCase):
    def test_menu_hierarchy(self):
        expected = {
            'step_management_costs.menu_management_budget': ['Plantillas', 'Presupuesto', 'Informe de presupuestos'],
            'step_management_menu.budget_templates': ['Plantillas', 'Cargar plantillas Excel'],
            'step_management_menu.budgets': ['Crear desde Plantilla', 'Carga desde Excel', 'Presupuesto agrícola',
                                              'Presupuesto general', 'Presupuesto maquinaria'],
            'step_management_menu.budget_reports': ['Análisis por indicador', 'Distribución mensual', 'Data presupuesto',
                                                     'Resumen presupuesto', 'Jornadas estimadas', 'Presupuesto CCosto', 'Presupuesto labor'],
            'step_management_costs.menu_management_masters': ['Tipos de cambio estimados', 'Planillas de carga histórica',
                                                               'Actividades', 'Labores agrícolas'],
            'step_management_costs.menu_management_configuration': ['Generales', 'Presupuesto', 'Estimación'],
            'step_management_menu.configuration_general': ['Temporadas', 'Especies', 'Grupos de variedad',
                                                            'Variedades', 'Fundos', 'Sectores'],
            'step_management_menu.configuration_budget': ['Planes de costos reales', 'Grupos de presupuestos',
                                                           'Origen de presupuesto', 'Versión de presupuesto', 'UdM cálculo presupuesto'],
            'step_management_menu.configuration_estimation': ['Versiones de estimación', 'Unidades de estimación', 'Categoría de fruta',
                                                               'Clase de fruta', 'Grupos de calibres', 'Calibres de fruta', 'Calidades de fruta'],
        }
        for xmlid, names in expected.items():
            menu = self.env.ref(xmlid).with_context(lang='en_US')
            self.assertEqual(menu.child_id.sorted('sequence').mapped('name'), names, xmlid)
        self.assertEqual(self.env.ref('step_budget_design.activity_catalog_menu').action,
                         self.env.ref('step_budget_design.activity_catalog_action'))
        self.assertEqual(self.env.ref('step_inventory_fruit_tag.menu_fruit_quality').action,
                         self.env.ref('step_inventory_fruit_tag.action_fruit_quality'))
        self.assertEqual(self.env.ref('step_management_costs.menu_operational_budget').action,
                         self.env.ref('step_management_costs.action_operational_budget_agricultural'))

    def test_agricultural_labor_uses_native_products(self):
        action = self.env.ref('step_management_menu.action_agricultural_labor')
        self.assertEqual(action.res_model, 'product.template')
        defaults = safe_eval(action.context)
        self.assertEqual(defaults, {'default_type': 'service', 'default_is_labor': True})
        products = self.env['product.template']
        labor = products.create({'name': 'T383 labor QA', 'type': 'service', 'is_labor': True, 'grupo_labor': 'cosecha'})
        regular = products.create({'name': 'T383 ordinary service QA', 'type': 'service', 'is_labor': False})
        good = products.create({'name': 'T383 material QA', 'type': 'consu', 'is_labor': True, 'grupo_labor': 'cosecha'})
        domain = safe_eval(action.domain) + [('id', 'in', (labor | regular | good).ids)]
        self.assertEqual(products.search(domain), labor)
        self.assertIn('is_labor', products.get_view(view_type='form')['arch'])
