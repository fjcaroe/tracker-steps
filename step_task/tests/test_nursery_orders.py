from lxml import etree

from odoo import Command
from odoo.exceptions import ValidationError
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestNurseryOrders(TransactionCase):
    def setUp(self):
        super().setUp()
        if not {"step_nursery_company"} <= set(self.env.company._fields):
            self.skipTest("The Nursery configuration addon is not installed")
        self.env.company.step_nursery_company = True
        plan = self.env["account.analytic.plan"].create({"name": "QA centros Task"})
        self.parent = self.env["account.analytic.account"].create({
            "name": "QA padre Task", "plan_id": plan.id, "company_id": self.env.company.id, "step_cost_pool": True,
        })
        self.child = self.env["account.analytic.account"].create({
            "name": "QA hijo Task", "plan_id": plan.id, "company_id": self.env.company.id,
            "step_cost_parent_id": self.parent.id,
        })
        self.employee = self.env["hr.employee"].create({"name": "QA Operario Task", "company_id": self.env.company.id})
        self.labor = self.env["product.template"].create({"name": "QA Labor Task", "is_labor": True})
        self.lines = {"employee_id": self.employee.id, "labor_id": self.labor.id,
                      "uom_id": self.labor.uom_id.id, "quantity": 2}
        self.orders = self.env["step.tarja"]

    def _general(self, **values):
        return self.orders.create({
            "name": "QA OT General", "mobile_status": "reviewed", "task_order_scope": "general",
            "task_parent_cost_id": self.parent.id, **values,
        })

    def test_general_posts_header_center_without_rewriting_registry(self):
        order = self._general(tarja_registry=[
            Command.create(dict(self.lines, mobile_uid="qa-general-1")),
            Command.create(dict(self.lines, mobile_uid="qa-general-2")),
        ])
        order.action_task_transmit()
        self.assertEqual(order.mobile_status, "sent")
        self.assertFalse(order.task_production_id)
        self.assertFalse(order.task_workorder_id)
        self.assertEqual(len(order.tarja_registry), 2)
        self.assertFalse(order.tarja_registry.cost_id)
        self.assertEqual(order.tarja_line.cost_id, self.parent)
        self.assertEqual(order.tarja_line.quantity, 4)
        order.action_task_transmit()
        self.assertEqual(len(order.tarja_line), 1)

    def test_general_rejects_line_center_and_child_center_in_header(self):
        with self.assertRaises(ValidationError), self.cr.savepoint():
            self._general(tarja_registry=[Command.create(dict(self.lines, cost_id=self.child.id))])
        with self.assertRaises(ValidationError), self.cr.savepoint():
            self._general(task_parent_cost_id=self.child.id)

    def test_detailed_costing_keeps_line_center(self):
        order = self.orders.create({
            "name": "QA OT Detallada", "task_order_scope": "detailed", "mobile_status": "reviewed",
            "tarja_registry": [Command.create(dict(self.lines, cost_id=self.child.id))],
        })
        order.action_task_transmit()
        self.assertEqual(order.tarja_line.cost_id, self.child)

    def test_scope_controls_in_both_forms(self):
        for ref in ("step_task.view_step_tarja_task_form", "step_hr.view_step_tarja_form"):
            form = etree.fromstring(self.orders.get_view(view_id=self.env.ref(ref).id, view_type="form")["arch"])
            self.assertTrue(form.xpath("//field[@name='task_order_scope']"))
            self.assertTrue(form.xpath("//list/field[@name='cost_id'][@column_invisible]"))
