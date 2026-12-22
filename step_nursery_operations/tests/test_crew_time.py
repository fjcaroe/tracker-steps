from datetime import datetime, timedelta
from unittest.mock import patch

from odoo import Command
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import Form, TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestNurseryCrewTime(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env, company = cls.env, cls.env.company
        cls.operator = env["res.users"].with_context(no_reset_password=True).create({
            "name": "QA Operación de cuadrillas", "login": "qa-nursery-crew-time",
            "company_id": company.id, "company_ids": [Command.set(company.ids)],
            "groups_id": [Command.set(env.ref("step_nursery_operations.group_nursery_operator").ids)],
        })
        cls.wizards = env["step.nursery.crew.time"].with_user(cls.operator)
        cls.start = datetime(2026, 12, 15, 12)
        cls.end = cls.start + timedelta(hours=2)
        cls.people = env["hr.employee"].create([
            {"name": "QA Persona %s" % number, "company_id": company.id} for number in range(3)
        ])
        cls.contract = env["hr.contract"].create({
            "name": "QA Contrato de vivero", "employee_id": cls.people[0].id,
            "company_id": company.id, "state": "open", "date_start": "2026-01-01",
            "resource_calendar_id": company.resource_calendar_id.id, "wage": 800000,
        })
        product, seed = env["product.product"].create([
            {"name": "QA Plantín cuadrilla", "is_storable": True},
            {"name": "QA Semilla cuadrilla", "is_storable": True},
        ])
        center = env["mrp.workcenter"].create({"name": "QA Centro cuadrilla", "company_id": company.id})
        bom = env["mrp.bom"].create({
            "product_tmpl_id": product.product_tmpl_id.id, "product_qty": 1,
            "bom_line_ids": [Command.create({"product_id": seed.id, "product_qty": 1})],
            "operation_ids": [Command.create({"name": name, "workcenter_id": center.id, "sequence": seq})
                              for seq, name in [(10, "Siembra"), (20, "Crecimiento")]],
        })
        cls.mo = env["mrp.production"].create({
            "company_id": company.id, "product_id": product.id, "product_uom_id": product.uom_id.id,
            "product_qty": 5, "bom_id": bom.id, "step_nursery_order": True,
        })
        cls.mo.action_confirm()
        cls.order, cls.other = cls.mo.workorder_ids.sorted("sequence")
        cls.order.write({"step_nursery_shift_count": 2, "step_nursery_shift_hours": 8})
        cls.crew = cls._crew("propio", cls.people[:2])

    @classmethod
    def _crew(cls, kind, employees):
        relation = "salary_line" if kind == "propio" else "contract_line"
        contractor = cls.env["res.partner"]
        if kind == "contratista":
            contractor = contractor.create({"name": "QA Contratista de vivero", "step_contra": True})
            employees.write({"is_contratista": True, "contratista_id": contractor.id})
        with patch.object(type(cls.env["ir.sequence"]), "next_by_code", return_value="QA"):
            return cls.env["hr.salary.custom"].create({
                "name": "QA Cuadrilla", "group_type": kind, "company_id": cls.env.company.id,
                "partner_id": contractor.id,
                "state": "progress", "date_init": cls.start, "date_to": cls.end + timedelta(hours=4),
                relation: [Command.create({"employee_id": employee.id}) for employee in employees],
            })

    def _wizard(self, **values):
        return self.wizards.create({
            "workorder_id": self.order.id, "crew_id": self.crew.id, "employee_ids": [Command.set(self.people[:2].ids)],
            "date_start": self.start, "date_end": self.end, "shift": 2, **values,
        })

    def test_review_and_register_native_productivity_with_pending_rate(self):
        action = self.order.with_user(self.operator).action_nursery_crew_time()
        self.assertEqual(action["res_model"], self.wizards._name)
        menu = self.env.ref("step_nursery_operations.menu_nursery_crew_time")
        self.assertEqual(menu.action.id, self.env.ref("step_nursery_operations.action_nursery_crew_time").id)
        with Form(self.wizards.with_context(**action["context"])) as form:
            form.crew_id = self.crew
            self.assertEqual(len(form.employee_ids), 2)
            form.date_end = self.end
            form.shift = 2
        wizard = form.record
        self.assertEqual((wizard.employee_count, wizard.hours, wizard.total_hours), (2, 2, 4))
        result = wizard.action_register()
        self.assertEqual(result["params"]["type"], "warning")
        times = self.order.time_ids
        self.assertEqual(len(times), 2)
        self.assertEqual(times.employee_id, self.people[:2])
        self.assertEqual(times.step_nursery_crew_id, self.crew)
        self.assertEqual(times.mapped("step_nursery_shift_number"), [2, 2])
        self.assertEqual(times.mapped("step_nursery_hours_worked"), [2, 2])
        recorded = times.filtered(lambda row: row.employee_id == self.people[0])
        self.assertTrue(recorded.step_nursery_contract_found)
        self.assertAlmostEqual(recorded.step_nursery_employee_cost, self.contract.cost_hora * 2,
                               delta=self.env.company.currency_id.rounding)
        self.assertEqual(self.order.step_nursery_personnel_cost, recorded.step_nursery_employee_cost)
        self.assertFalse((times - recorded).step_nursery_contract_found)
        self.assertEqual(self.crew.state, "progress")

    def test_overlap_across_workorders_is_atomic_but_adjacent_intervals_are_valid(self):
        first = self._wizard(employee_ids=[Command.set(self.people[:1].ids)])
        first.action_register()
        with self.assertRaises(ValidationError):
            first.action_register()
        with self.assertRaises(ValidationError):
            self._wizard(workorder_id=self.other.id, date_start=self.end - timedelta(minutes=1),
                         date_end=self.end + timedelta(hours=1)).action_register()
        self.assertFalse(self.other.time_ids)
        self._wizard(workorder_id=self.other.id, date_start=self.end,
                     date_end=self.end + timedelta(hours=1)).action_register()
        self.assertEqual(len(self.other.time_ids), 2)
        self.assertEqual(len(self.order.time_ids), 1)

    def test_assigned_people_contractors_and_unlisted_employees(self):
        self.order.employee_assigned_ids = self.people[1:]
        selection = self._wizard(crew_id=False, employee_ids=[Command.set(self.people[1:].ids)])
        self.assertEqual(selection.available_employee_ids, self.people[1:])
        self.assertEqual(self._wizard().available_employee_ids, self.people[1:2])
        with self.assertRaises(ValidationError):
            self._wizard().action_register()
        crew = self._crew("contratista", self.people[2:])
        wizard = self._wizard(crew_id=crew.id, employee_ids=[Command.set(self.people[2:].ids)])
        self.assertEqual(wizard.available_employee_ids, self.people[2:])
        wizard.action_register()
        self.assertEqual(self.order.time_ids.employee_id, self.people[2:])
        self.assertEqual(self.order.time_ids.step_nursery_crew_id, crew)
        single = self._wizard(crew_id=False, employee_ids=[Command.set(self.people[1:2].ids)])
        single.action_register()
        self.assertEqual(len(self.order.time_ids), 2)

    def test_open_time_blocks_the_batch_and_removed_member_cannot_be_submitted(self):
        wizard = self._wizard()
        self.env["mrp.workcenter.productivity"].create({
            "workorder_id": self.other.id, "workcenter_id": self.other.workcenter_id.id,
            "employee_id": self.people[1].id, "date_start": self.start - timedelta(minutes=10),
            "loss_id": self.env["mrp.workcenter.productivity.loss"].search(
                [("loss_type", "=", "productive")], limit=1,
            ).id,
        })
        with self.assertRaises(ValidationError):
            wizard.action_register()
        self.assertFalse(self.order.time_ids)
        self.crew.salary_line.filtered(lambda line: line.employee_id == self.people[0]).unlink()
        with self.assertRaises(ValidationError):
            self._wizard(employee_ids=[Command.set(self.people[:1].ids)]).action_register()
        self.assertFalse(self.order.time_ids)

    def test_archived_participant_is_rejected_at_submission(self):
        wizard = self._wizard()
        self.assertEqual(wizard.available_employee_ids, self.people[:2])
        self.people[1].active = False
        self.assertEqual(wizard._eligible_employees(), self.people[:1])
        with self.assertRaises(ValidationError):
            wizard.action_register()
        self.assertFalse(self.order.time_ids)

    def test_crew_cannot_import_people_outside_the_active_company(self):
        other_company = self.env["res.company"].create({"name": "QA Empresa de cuadrillas"})
        outsider = self.env["hr.employee"].create({"name": "QA Personal externo", "company_id": other_company.id})
        self.crew.write({"salary_line": [Command.create({"employee_id": outsider.id})]})
        self.assertEqual(self._wizard().available_employee_ids, self.people[:2])
        with self.assertRaises(UserError), self.cr.savepoint():
            self._wizard(employee_ids=[Command.set(outsider.ids)]).action_register()
        self.assertFalse(self.order.time_ids)

    def test_revalidate_approval_shift_crew_and_order_at_submission(self):
        wizard = self._wizard()
        self.order.operation_id.step_nursery_requires_approval = True
        with self.assertRaises(UserError):
            wizard.action_register()
        self.order.operation_id.step_nursery_requires_approval = False
        for values in ({"shift": 0}, {"shift": 3}, {"date_end": self.start},
                       {"date_start": self.start - timedelta(minutes=1)}, {"date_end": self.end + timedelta(days=1)}):
            with self.subTest(values=values), self.assertRaises(ValidationError):
                self._wizard(**values).action_register()
        self.crew.action_draft()
        with self.assertRaises(ValidationError):
            wizard.action_register()
        self.crew.action_progress()
        self.order.state = "done"
        with self.assertRaises(UserError):
            wizard.action_register()
        self.assertFalse(self.order.time_ids)

    def test_only_nursery_operators_can_submit(self):
        user = self.env["res.users"].with_context(no_reset_password=True).create({
            "name": "QA Fabricación", "login": "qa-mrp-no-crew-time",
            "company_id": self.env.company.id, "company_ids": [Command.set(self.env.company.ids)],
            "groups_id": [Command.set(self.env.ref("mrp.group_mrp_user").ids)],
        })
        with self.assertRaises(AccessError):
            self.order.with_user(user).action_nursery_crew_time()
        with self.assertRaises(AccessError):
            self.wizards.with_user(user).check_access("create")
