from datetime import date

from lxml import etree

from odoo import Command
from odoo.tests import Form, TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestPayrollMovementHours(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.movement_model = cls.env["hr.employee.movement"]
        cls.day = date(2026, 11, 30)
        movement_types = cls.env["hr.employee.movement.type"].search([
            ("name", "in", ["Horas extra manual", "Horas extras no pactadas"]),
            ("earn_type", "=", "imponible"),
            ("salary_rule_id.active", "=", True),
        ])
        cls.movement_type = movement_types.filtered(lambda record: record.name == "Horas extra manual")[:1] or movement_types[:1]
        assert cls.movement_type, "An active native overtime movement and salary rule are required"
        cls.form_view = cls.env.ref("l10n_cl_simpledigital_payroll.view_hr_employee_movement_form")

    def contract(self, wage, hourly_wage):
        employee = self.env["hr.employee"].create({"name": "T254 test employee"})
        contract = self.env["hr.contract"].create({
            "name": "T254 test contract",
            "employee_id": employee.id,
            "structure_type_id": self.movement_type.salary_rule_id.struct_id.type_id.id,
            "date_start": self.day.replace(day=1),
            "date_end": self.day,
            "state": "open",
            "wage_type": "hourly" if hourly_wage else "monthly",
            "wage": wage,
            "hourly_wage": hourly_wage,
        })
        self.assertEqual(employee.contract_id, contract)
        return contract

    def test_native_form_and_payroll_rule(self):
        contract = self.contract(wage=900000, hourly_wage=4000)
        form = Form(self.movement_model, view=self.form_view)
        form.movement_type_id = self.movement_type
        form.date = self.day
        with form.movement_line_ids.new() as line:
            line.employee_id = contract.employee_id
            line.hours = 2.5
            self.assertAlmostEqual(line.amount, 15000)
        movement = form.save()
        self.assertAlmostEqual(movement.total_amount, 15000)
        self.assertTrue(movement.movement_line_ids.is_amount_readonly)

        rule = self.movement_type.salary_rule_id
        payslip = self.env["hr.payslip"].new({
            "employee_id": contract.employee_id.id,
            "contract_id": contract.id,
            "company_id": movement.company_id.id,
            "date_from": self.day.replace(day=1),
            "date_to": self.day,
            "struct_id": rule.struct_id.id,
        })
        values = {"contract": contract, "payslip": payslip}
        self.assertTrue(rule._satisfy_condition(values))
        amount, quantity, rate = rule._compute_rule(values)
        self.assertAlmostEqual(amount * quantity * rate / 100, 15000)

    def test_monthly_fallback_and_manual_amount_without_hours(self):
        contract = self.contract(wage=900000, hourly_wage=0)
        values = {"employee_id": contract.employee_id.id}
        movement = self.movement_model.create({
            "movement_type_id": self.movement_type.id,
            "date": self.day,
            "movement_line_ids": [
                Command.create({**values, "hours": 2}),
                Command.create({**values, "amount": 6500}),
            ],
        })
        calculated, manual = movement.movement_line_ids
        self.assertEqual(calculated.hours, 2)
        self.assertAlmostEqual(calculated.amount, 15000, delta=1)
        self.assertEqual(manual.amount, 6500)
        self.assertFalse(manual.is_amount_readonly)

    def test_quantity_is_visible_before_amount(self):
        view = self.movement_model.get_view(self.form_view.id, "form")
        tree = etree.fromstring(view["arch"].encode())
        hours, = tree.xpath("//field[@name='movement_line_ids']/list/field[@name='hours']")
        self.assertIsNone(hours.get("optional"))
        self.assertEqual(hours.getnext().get("name"), "amount")
