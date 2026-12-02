from odoo import Command
from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, tagged
from odoo.tests.common import new_test_user


@tagged('post_install', '-at_install')
class HarvestReportCase(TransactionCase):
    def setUp(self):
        super().setUp()
        self.company = self.env['res.company'].create({
            'name': 'Private harvest reporting', 'harvest_hours_per_day': 7,
        })
        self.env = self.env(context=dict(self.env.context, allowed_company_ids=self.company.ids))
        self.workers = self.env['hr.employee'].create([
            {'name': 'Harvest report worker %s' % i, 'company_id': self.company.id}
            for i in range(2)
        ])
        self.registry = self.env['step.cosecha.registry']
        self.report = self.env['step.harvest.report']
        self.box = self.env.ref('uom.product_uom_unit')
        self.kg = self.env.ref('uom.product_uom_kgm')

    def order(self, **values):
        return self.registry.create({
            'name': 'Private OT', 'company_id': self.company.id,
            'type_tarea': 'contratista', 'state': 'costo',
            'date': '2026-12-02 01:15:00', 'product_uom_id': self.box.id, **values,
        })

    def test_report_allocates_declared_kilos_and_sums_native_costs(self):
        order = self.order(
            tarja_kg=77, tarja_cajas=20,
            registry_tarja_line=[Command.create({
                'employee_id': worker.id, 'uom_id': self.box.id, 'quantity': boxes,
                'hrs': 7, 'tarifa': 10, 'harvest_bonus': 2,
            }) for worker, boxes in zip(self.workers, (5, 15))],
        )
        self.env.flush_all()
        rows = self.report.search([('registry_id', '=', order.id)]).sorted('employee_id')
        self.assertEqual(rows.mapped('boxes'), [5, 15])
        self.assertEqual(rows.mapped('kilos'), [19.25, 57.75])
        self.assertEqual(rows.mapped('days'), [1, 1])
        self.assertEqual(rows.mapped('deal'), [50, 150])
        self.assertEqual(rows.mapped('total_cost'), [52, 152])
        groups = self.report.read_group([('registry_id', '=', order.id)], ['kilos:sum'], ['operation_day:day'])
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]['__range']['operation_day:day']['from'], '2026-12-01')
        self.assertEqual(groups[0]['kilos'], 77)
        order.registry_tarja_line[0].tarifa = 20
        self.env.flush_all()
        rows.invalidate_recordset()
        self.assertEqual(rows.mapped('deal'), [100, 150])

    def test_own_delivery_weight_and_native_hours_are_counted_once(self):
        worker = self.workers[0]
        order = self.order(type_tarea='propio', product_uom_id=self.kg.id,
            registry_line=[Command.create({
                'employee_id': worker.id, 'quantity': 35, 'hrs': 6, 'hrs_extra': 1,
                'uom_id': self.kg.id, 'tarifa': 20,
            })],
            tarja_registry_line=[Command.create({
                'employee_id': worker.id, 'qty_caja': 5, 'qty_kg': weight,
            }) for weight in (15, 20)],
        )
        self.env.flush_all()
        row = self.report.search([('registry_id', '=', order.id)])
        row.ensure_one()
        self.assertEqual((row.boxes, row.kilos, row.hours, row.days), (10, 35, 7, 1))
        self.assertEqual(row.company_cost, order.registry_line.cost_empresa)
        self.assertEqual(row.total_cost, row.company_cost)

    def test_unassigned_header_is_visible_and_report_obeys_company_and_read_only(self):
        order = self.order(tarja_kg=40, tarja_cajas=10)
        foreign = self.env['res.company'].create({'name': 'Private foreign harvest reporting'})
        self.order(company_id=foreign.id, tarja_kg=999)
        user = new_test_user(self.env, login='harvest-report-user', groups='base.group_user',
                             company_id=self.company.id, company_ids=[Command.set(self.company.ids)])
        self.env.flush_all()
        rows = self.report.with_user(user).search([])
        self.assertEqual(rows.registry_id, order)
        self.assertFalse(rows.employee_id)
        self.assertEqual((rows.boxes, rows.kilos), (10, 40))
        with self.assertRaises(AccessError):
            rows.write({'boxes': 100})
        actions = ('action_harvest_report', 'action_harvest_charts', 'action_harvest_workers')
        for action in actions:
            ref = self.env.ref('step_cosecha_operations.' + action)
            response = rows.get_views(ref._get_action_dict()['views'] + [(False, 'search')])
            self.assertIn('form', response['views'])
