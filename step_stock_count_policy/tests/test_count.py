from datetime import date, timedelta

from odoo import Command, fields
from odoo.exceptions import AccessError, UserError
from odoo.tests import Form, TransactionCase, tagged
from odoo.tests.common import new_test_user


@tagged("post_install", "-at_install")
class TestStockCountPolicy(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.staff = new_test_user(cls.env, login="t303-counter", groups="stock.group_stock_user",
                                  company_id=cls.company.id)
        cls.manager = new_test_user(cls.env, login="t303-validator", groups="stock.group_stock_manager",
                                    company_id=cls.company.id)
        cls.category = cls.env["product.category"].create({"name": "T303", "step_count_frequency": "daily"})
        cls.product = cls.env["product.product"].create({
            "name": "T303 Repuesto", "is_storable": True, "categ_id": cls.category.id,
            "company_id": cls.company.id,
        })
        cls.location = cls.env["stock.location"].create({
            "name": "T303", "usage": "internal", "company_id": cls.company.id,
        })

    def _schedule(self, plan_date):
        wizard_model = self.env["step.stock.count.planner"].with_user(self.manager)
        with Form(wizard_model) as planner:
            planner.product_id = self.product
            planner.location_id = self.location
            planner.beginning = plan_date
            planner.ending = plan_date
            planner.user_ids.add(self.staff)
            planner.user_ids.add(self.manager)
        return wizard_model.browse(planner.record.id).action_schedule()

    def test_inheritance_and_anchored_quarterly_dates(self):
        self.assertEqual(self.product.product_tmpl_id._step_count_effective_policy(), self.category)
        self.product.product_tmpl_id.write({
            "step_count_override": True, "step_count_frequency": "quarterly", "step_count_month": "2",
            "step_count_weekday": "0", "step_count_week": "2",
        })
        policy = self.product.product_tmpl_id._step_count_effective_policy()
        self.assertEqual(policy._step_count_dates(date(2026, 1, 1), date(2026, 8, 31)),
                         [date(2026, 2, 9), date(2026, 5, 11), date(2026, 8, 10)])

    def test_native_inventory_credits_every_assignee(self):
        today = fields.Date.context_today(self.env.user)
        result = self._schedule(today)
        plan, = self.env["step.stock.count.plan"].search(result["domain"])
        self.assertEqual(self._schedule(today)["domain"], result["domain"])
        team = self.staff | self.manager
        self.assertEqual(plan.assignment_ids.user_id, team)
        self.assertEqual(plan.assignment_ids.event_id.user_id, team)
        self.assertEqual(plan.assignment_ids.activity_id.user_id, team)
        quant_model = self.env["stock.quant"]
        quant_model._update_available_quantity(self.product, self.location, 10)
        quant = quant_model.search(plan._quant_domain())
        with self.assertRaises(UserError), self.cr.savepoint():
            plan.with_user(self.manager).action_validate()
        open_inventory = plan.with_user(self.staff).action_open_quants()
        self.assertEqual(open_inventory["res_model"], "stock.quant")
        quant.with_user(self.staff).with_context(**open_inventory["context"]).inventory_quantity = 8
        self.assertEqual(quant.step_count_plan_id, plan)
        with self.assertRaises(AccessError), self.cr.savepoint():
            plan.with_user(self.staff).action_validate()
        plan.with_user(self.manager).action_validate()
        self.assertEqual(quant.quantity, 8)
        self.assertEqual(plan.validator_id, self.manager)
        self.assertEqual(plan.assignment_ids.mapped("completed"), [1, 1])
        self.assertEqual(plan.assignment_ids.mapped("on_time"), [1, 1])
        self.assertTrue(plan.move_ids and all(m.state == "done" and m.is_inventory for m in plan.move_ids))
        self.assertFalse(plan.assignment_ids.activity_id.filtered("active"))
        self.assertFalse(quant.step_count_plan_id)

    def test_calendar_has_activities_without_mail(self):
        tomorrow = fields.Date.context_today(self.env.user) + timedelta(days=1)
        mail = self.env["mail.mail"].sudo()
        before = mail.search_count([])
        action = self._schedule(tomorrow)
        plan, = self.env["step.stock.count.plan"].search(action["domain"])
        self.assertEqual(len(plan.assignment_ids.event_id), 2)
        self.assertEqual(len(plan.assignment_ids.activity_id), 2)
        self.assertEqual(mail.search_count([]), before)
