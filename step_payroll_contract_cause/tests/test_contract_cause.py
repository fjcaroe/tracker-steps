from datetime import timedelta

from odoo import fields
from odoo.exceptions import UserError, ValidationError
from odoo.tests import Form, TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestContractCause(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.today = fields.Date.today()
        cls.cause = cls.env["step.hr.termination.cause"].create({
            "name": "Vencimiento de prueba", "code": "T253-TEST",
        })

    def make_contract(self, state="open", end=None):
        employee = self.env["hr.employee"].create({"name": "T253 prueba"})
        return self.env["hr.contract"].create({
            "name": "T253 prueba",
            "employee_id": employee.id,
            "wage": 600000,
            "date_start": self.today - timedelta(days=20),
            "date_end": end or self.today + timedelta(days=10),
            "state": state,
        })

    def open_wizard(self, contract, cause):
        action = contract.action_request_expiry()
        wizard = Form(
            self.env[action["res_model"]].with_context(**action["context"]),
            view=action["views"][0][0],
        )
        wizard.cause_id = cause
        return wizard.save()

    def test_form_confirms_cause_and_preserves_ending_date(self):
        contract = self.make_contract()
        end = contract.date_end
        with self.assertRaises(UserError):
            contract.write({"state": "close"})
        wizard = self.open_wizard(contract, self.cause)
        self.assertEqual(contract.state, "open")
        wizard.action_confirm()
        self.assertEqual(contract.state, "close")
        self.assertEqual(contract.date_end, end)
        self.assertEqual(contract.termination_cause_id, self.cause)
        with self.assertRaises(UserError):
            wizard.action_confirm()

    def test_backdating_and_scheduled_expiry_wait_for_hr(self):
        contract = self.make_contract()
        contract.date_end = self.today - timedelta(days=1)
        self.assertEqual(contract.state, "open")
        contract.with_context(from_cron=True, mail_activity_quick_update=True).update_state()
        self.assertEqual(contract.state, "open")
        self.assertFalse(contract.termination_cause_id)
        self.open_wizard(contract, self.cause).action_confirm()
        self.assertEqual(contract.state, "close")

    def test_historical_contract_accepts_cause_without_reopening(self):
        contract = self.make_contract(state="close")
        old_date = contract.date_end
        self.open_wizard(contract, self.cause).action_confirm()
        self.assertEqual(contract.state, "close")
        self.assertEqual(contract.date_end, old_date)
        self.assertEqual(contract.termination_cause_id, self.cause)

    def test_rejects_cause_from_another_company(self):
        contract = self.make_contract()
        other_company = self.env["res.company"].create({"name": "T253 segunda compañía"})
        self.cause.company_id = other_company
        with self.assertRaises(ValidationError), self.env.cr.savepoint():
            contract.write({"state": "close", "termination_cause_id": self.cause.id})
        self.assertEqual(contract.state, "open")

    def test_native_severance_supplies_its_existing_cause(self):
        contract = self.make_contract()
        severance = self.env["hr.severance"].create({
            "company_id": contract.company_id.id,
            "contract_id": contract.id,
            "causal_id": self.cause.id,
            "date_termino": contract.date_end,
            "income_type": "fija",
        })
        severance.state = "accounted"
        severance.action_close()
        self.assertEqual(severance.state, "closed")
        self.assertEqual(contract.state, "close")
        self.assertEqual(contract.termination_cause_id, self.cause)
