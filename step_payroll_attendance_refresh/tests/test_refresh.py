from datetime import date

from odoo import Command
from odoo.tests import TransactionCase, tagged
from odoo.addons.step_hr_contract_days.tests.common import ContractDaysFixture


@tagged("post_install", "-at_install")
class TestAttendanceRefresh(ContractDaysFixture, TransactionCase):
    def _chilean(self, exit=None):
        structure = self._structure("Nómina Chile")
        return self._slip(structure=structure, month=12, exit=exit)

    def test_cancelled_absence_is_removed_on_compute(self):
        slip = self._chilean()
        kind = self._type("LEAVECL130")
        slip.worked_days_line_ids = [Command.clear(), Command.create({
            "work_entry_type_id": self.work.id, "number_of_days": 26,
            "number_of_hours": 208, "amount": 520000}), Command.create({
            "work_entry_type_id": kind.id, "number_of_days": 4, "number_of_hours": 32})]
        slip.compute_sheet()
        self.assertEqual(slip.worked_days_line_ids.work_entry_type_id, self.work)
        self.assertEqual(slip.worked_days_line_ids.number_of_days, 30)
        self.assertEqual(slip.worked_days_line_ids.amount, 600000)
        before = slip.worked_days_line_ids.read(["number_of_days", "number_of_hours", "amount"])
        slip.compute_sheet()
        self.assertEqual(slip.worked_days_line_ids.read(["number_of_days", "number_of_hours", "amount"]), before)

    def test_approved_absence_without_generated_entry_cancels_only_contract_day(self):
        slip = self._chilean(exit=1)
        kind = self._type("LEAVECL130")
        leave = self._leave(slip, kind, date(2026, 12, 1), date(2026, 12, 1), unpaid=True)
        entries = self.scope["hr.work.entry"].search([
            ("employee_id", "=", slip.employee_id.id), ("work_entry_type_id", "=", kind.id)])
        entries.write({"state": "cancelled"})
        inputs = slip.input_line_ids.read()
        slip.compute_sheet()
        work = slip.worked_days_line_ids.filtered(lambda line: line.work_entry_type_id == self.work)
        absence = slip.worked_days_line_ids.filtered(lambda line: line.work_entry_type_id == kind)
        self.assertEqual(sum(work.mapped("number_of_days")), 0)
        self.assertEqual(sum(work.mapped("amount")), 0)
        self.assertEqual(absence.number_of_days, 1)
        self.assertEqual(leave.state, "validate")
        self.assertEqual(slip.input_line_ids.read(), inputs)
        self.assertTrue(all(entry.state == "cancelled" for entry in entries))

    def test_generated_absence_is_not_deducted_twice(self):
        slip = self._chilean()
        kind = self._type("LEAVECL130")
        self._leave(slip, kind, date(2026, 12, 1), date(2026, 12, 1), unpaid=True)
        slip.compute_sheet()
        work = slip.worked_days_line_ids.filtered(lambda line: line.work_entry_type_id == self.work)
        self.assertEqual(work.number_of_days, 29)
        self.assertEqual(work.amount, 580000)
        slip.compute_sheet()
        self.assertEqual(work.exists().number_of_days if work.exists() else
                         slip.worked_days_line_ids.filtered(lambda line: line.work_entry_type_id == self.work).number_of_days, 29)

    def test_other_structures_keep_their_existing_worked_days(self):
        slip = self._slip()
        before = slip.worked_days_line_ids.read(["number_of_days", "number_of_hours", "amount"])
        slip.compute_sheet()
        self.assertEqual(slip.worked_days_line_ids.read(["number_of_days", "number_of_hours", "amount"]), before)
