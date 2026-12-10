from odoo import Command
from odoo.tests import Form, TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestMiningPersonnel(TransactionCase):
    def test_employee_form_uses_company_and_stores_license(self):
        company = self.env.company
        employee = self.env["hr.employee"].create({
            "name": "T309", "company_id": company.id, "country_id": self.env.ref("base.cl").id,
            "identification_id": "11.111.111-1", "gender": "other", "birthday": "1990-01-01",
        })
        self.assertFalse(employee.step_mining_company)

        with Form(company) as company_form:
            company_form.step_mining_company = True

        self.assertTrue(employee.step_mining_company)
        with Form(employee) as form:
            form.step_mining_license_class = "A4"
            form.step_mining_license_number = "T309"
            form.step_mining_license_expiry = "2030-12-31"
            form.step_mining_driver = True
        employee.driving_license = b"aW1hZ2U="
        employee.invalidate_recordset()

        self.assertEqual(employee.step_mining_license_class, "A4")
        self.assertEqual(employee.step_mining_license_number, "T309")
        self.assertEqual(employee.step_mining_license_expiry.isoformat(), "2030-12-31")
        self.assertEqual(employee.driving_license, b"aW1hZ2U=")
        self.assertTrue(employee.step_mining_driver)
        self.assertFalse(employee.step_mining_operator)

        user = self.env["res.users"].with_context(no_reset_password=True).create({
            "name": "T309 Fleet",
            "login": "t309-fleet-test",
            "groups_id": [Command.set(self.env.ref("base.group_user").ids)],
        })
        fields = employee.with_user(user).fields_get([
            "driving_license", "step_mining_license_number", "step_mining_license_expiry",
        ])
        self.assertFalse(fields)
