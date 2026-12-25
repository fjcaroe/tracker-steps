from datetime import date

from odoo.exceptions import ValidationError
from odoo.tests import tagged
from odoo.tests.common import TransactionCase


@tagged("post_install", "-at_install")
class TestSSP(TransactionCase):
    def test_contract_form_and_date(self):
        employee = self.env["hr.employee"].create({"name": "SSP sintético"})
        contract = self.env["hr.contract"].create({
            "name": "SSP sintético", "employee_id": employee.id,
            "date_start": date(2024, 1, 1), "wage": 1000000,
            "income_tax_type": "1",
        })
        self.assertFalse(contract.step_ssp)
        draft = self.env["hr.contract"].new({
            "employee_id": employee.id, "date_start": date(2024, 1, 1), "step_ssp": "yes",
        })
        draft._onchange_step_ssp()
        self.assertEqual(draft.step_ssp_date, date(2025, 8, 1))
        contract.write({"step_ssp": "yes", "step_ssp_date": date(2025, 8, 1)})
        self.assertEqual(contract.step_ssp_date, date(2025, 8, 1))
        with self.assertRaises(ValidationError), self.env.cr.savepoint():
            contract.step_ssp_date = date(2025, 7, 31)
        with self.assertRaises(ValidationError), self.env.cr.savepoint():
            contract.step_ssp_date = False
        form = contract.get_view(view_type="form")["arch"]
        self.assertIn("step_ssp_date", form)
