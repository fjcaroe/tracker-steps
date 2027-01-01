from datetime import datetime, time

from lxml import etree
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import tagged
from odoo.addons.step_management_costs.tests.test_management_costs import ManagementCostsCommon


@tagged('post_install', '-at_install')
class TestWeeklyOrders(ManagementCostsCommon):
    def _make_weekly_plan(self, centers=None):
        budget = self._new_budget(centers=centers or [self.center_a, self.center_a2])
        budget.action_generate_lines()
        budget.with_user(self.user_approver).action_approve()
        plan = self.env['step.management.plan'].create({
            'description': 'QA weekly OP', 'budget_id': budget.id, 'company_id': self.company_a.id,
            'date_start': '2026-05-01', 'date_end': '2027-04-30',
        })
        self.env['step.management.plan.weekly.preview.wizard'].with_context(default_plan_id=plan.id).create({}).action_confirm()
        return plan

    def _crop_species(self, name):
        return self.env['step.especie'].create({'name': name, 'type_especie': 'frutal',
                                               'group_especie': 'fruta_h', 'company_id': self.company_a.id})

    def test_one_order_per_budget_week_all_centers_and_idempotence(self):
        species = self._crop_species('QA401 Cereza')
        (self.center_a | self.center_a2).write({'especie_id': species.id})
        plan = self._make_weekly_plan()
        task_ids = plan.line_ids.ids
        plan.with_user(self.user_approver).action_plan()
        orders = plan.production_order_ids
        weeks = set(zip(plan.line_ids.mapped('iso_year'), plan.line_ids.mapped('iso_week')))
        self.assertEqual(len(orders), len(weeks))
        for order in orders:
            self.assertEqual(order.center_ids, self.center_a | self.center_a2)
            self.assertFalse(order.center_id)
            self.assertEqual(order.state, 'authorized')
            self.assertEqual(order.species, species.name)
            self.assertEqual(order.budget_id.crop_species_id, species)
            self.assertRegex(order.name, r'^OP W\d{2}-\d{3,} ')
        plan.with_user(self.user_approver).action_plan()
        self.assertEqual(plan.production_order_ids, orders)
        self.assertEqual(plan.line_ids.ids, task_ids)

    def test_agricultural_budget_and_weekly_order_reject_mixed_species(self):
        first = self._crop_species('QA401 Cereza')
        second = self._crop_species('QA401 Manzana')
        self.center_a.especie_id = first
        self.center_a2.especie_id = second
        budget = self._new_budget(centers=[self.center_a, self.center_a2])
        with self.assertRaises(ValidationError):
            budget.action_generate_lines()
        self.assertFalse(budget.line_ids)
        self.center_a2.especie_id = first
        plan = self._make_weekly_plan()
        self.center_a2.especie_id = second
        with self.assertRaises(ValidationError):
            plan.with_user(self.user_approver).action_plan()
        self.assertFalse(plan.production_order_ids)

    def test_different_budgets_same_week_are_distinct(self):
        first, second = self._make_weekly_plan(), self._make_weekly_plan()
        (first | second).with_user(self.user_approver).action_plan()
        self.assertFalse(first.production_order_ids & second.production_order_ids)

    def test_second_plan_cannot_duplicate_budget_week(self):
        first = self._make_weekly_plan()
        first.with_user(self.user_approver).action_plan()
        second = self.env['step.management.plan'].create({
            'description': 'QA duplicate plan', 'budget_id': first.budget_id.id,
            'company_id': first.company_id.id, 'date_start': first.date_start, 'date_end': first.date_end,
        })
        self.env['step.management.plan.weekly.preview.wizard'].with_context(default_plan_id=second.id).create({}).action_confirm()
        with self.assertRaises(UserError):
            second.with_user(self.user_approver).action_plan()
        self.assertFalse(second.production_order_ids)

    def test_source_freeze_and_approval_permissions(self):
        plan = self._make_weekly_plan()
        with self.assertRaises(UserError):
            plan.with_user(self.user_operator).action_plan()
        plan.with_user(self.user_approver).action_plan()
        with self.assertRaises(UserError):
            plan.line_ids[:1].quantity = 999
        with self.assertRaises(UserError):
            plan.line_ids[:1].unlink()
        with self.assertRaises(UserError):
            plan.budget_id = False
        with self.assertRaises(UserError):
            self.env['step.management.plan.line'].create({
                'plan_id': plan.id, 'date': '2026-06-01', 'indicator': 'RPC append',
            })
        plan.line_ids[:1].state = 'in_progress'
        self.assertEqual(plan.line_ids[:1].state, 'in_progress')

    def test_authorization_rejects_lines_changed_after_preview(self):
        plan = self._make_weekly_plan()
        task = plan.line_ids[:1]
        order = self.env['step.management.production.order'].create({
            'company_id': plan.company_id.id, 'budget_id': plan.budget_id.id, 'plan_id': plan.id,
            'season': plan.season, 'iso_year': task.iso_year, 'iso_week': task.iso_week,
        })
        order._apply_op_commands(*order._build_op_commands())
        order.line_ids[:1].quantity += 1
        with self.assertRaises(UserError):
            order.with_user(self.user_approver).action_authorize()
        self.assertEqual(order.state, 'draft')

    def test_calendar_repair_preserves_pending_task_identity(self):
        plan = self._make_weekly_plan()
        ids = plan.line_ids.ids
        plan.line_ids.write({'iso_year': 2627})
        self.assertTrue(all(plan.line_ids.mapped('calendar_mismatch')))
        self.env['step.management.plan.weekly.preview.wizard'].with_context(default_plan_id=plan.id).create({}).action_confirm()
        self.assertEqual(plan.line_ids.ids, ids)
        self.assertFalse(any(plan.line_ids.mapped('calendar_mismatch')))
        plan.with_user(self.user_approver).action_plan()
        self.assertTrue(plan.production_order_ids)

    def operations(self, order):
        day = order.monday
        dt = datetime.combine(day, time(12))
        warehouse = self.env['stock.warehouse'].search([('company_id', '=', self.company_a.id)], limit=1)
        location = warehouse.lot_stock_id
        return [
            self.env['step.tarja'].create({'date': day, 'company_id': self.company_a.id, 'weekly_op_id': order.id}),
            self.env['step.hrs.machinery'].create({'date': day, 'company_id': self.company_a.id, 'weekly_op_id': order.id}),
            self.env['step.agriculture.application'].create({'fecha_hora_planificada': dt, 'company_id': self.company_a.id, 'weekly_op_id': order.id}),
            self.env['step.agriculture.irrigation'].create({'fecha_aplicacin': day, 'company_id': self.company_a.id, 'weekly_op_id': order.id}),
            self.env['stock.picking'].create({'picking_type_id': warehouse.int_type_id.id,
                'location_id': location.id, 'location_dest_id': location.id, 'scheduled_date': dt,
                'company_id': self.company_a.id, 'weekly_op_id': order.id}),
            self.env['account.move'].create({'move_type': 'in_invoice', 'invoice_date': day,
                'journal_id': self.purchase_journal.id, 'company_id': self.company_a.id, 'weekly_op_id': order.id}),
        ]

    def test_all_native_operations_link_and_keep_existing_fields(self):
        plan = self._make_weekly_plan()
        plan.with_user(self.user_approver).action_plan()
        order = plan.production_order_ids[-1]
        for record in self.operations(order):
            self.assertEqual(record.weekly_op_id, order)
            self.assertEqual((record.weekly_op_year, record.weekly_op_week), (order.iso_year, order.iso_week))
            view = etree.fromstring(record.get_view(view_type='form')['arch'])
            self.assertTrue(view.xpath('//field[@name="weekly_op_id"]'), record._name)
            with self.assertRaises(UserError):
                record.write({'company_id': self.company_b.id})
            field = record._weekly_date_field
            value = '2026-12-15 12:00:00' if record._fields[field].type == 'datetime' else '2026-12-15'
            with self.assertRaises(ValidationError):
                record.write({field: value})
            self.assertEqual(record.weekly_op_id, order)

    def test_company_rule_and_unapproved_order_cannot_be_selected(self):
        plan = self._make_weekly_plan()
        plan.with_user(self.user_approver).action_plan()
        order = plan.production_order_ids[:1]
        revision = order.with_user(self.user_approver)._create_revision()
        with self.assertRaises(ValidationError):
            self.env['step.hrs.machinery'].create({'date': order.monday, 'weekly_op_id': revision.id})
        with self.assertRaises(AccessError):
            order.with_user(self.user_operator).with_context(allowed_company_ids=[self.company_b.id]).read(['name'])
