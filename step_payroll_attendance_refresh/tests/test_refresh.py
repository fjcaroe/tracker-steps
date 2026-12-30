from datetime import date

from odoo import Command
from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged
from .common import ContractDaysFixture


@tagged("post_install", "-at_install")
class TestAttendanceRefresh(ContractDaysFixture, TransactionCase):
    def _chilean(self, exit=None):
        for model in ('previred.indicator', 'impuesto_2da_categoria'):
            masters = self.env[model].with_company(self.company)
            if not masters.search_count([('date', '>=', '2026-12-01'), ('date', '<=', '2026-12-31')]):
                masters.create({'name': 'Private attendance refresh period', 'date': '2026-12-01'})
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

    def test_closed_member_rejects_whole_batch_before_refresh(self):
        opened, closed = self._slip(), self._slip()
        closed.compute_sheet()
        closed.action_payslip_done()
        self.assertEqual(closed.state, 'done')
        before = self._snapshot(opened | closed)
        with self.assertRaises(UserError):
            (opened | closed).compute_sheet()
        self.assertEqual(self._snapshot(opened | closed), before)

    def test_paid_or_imported_history_flag_rejects_draft(self):
        for field in ('paid', 'step_history_locked'):
            if field not in self.scope['hr.payslip']._fields:
                continue
            slip = self._slip()
            self.env.flush_all()
            self.env.cr.execute('UPDATE hr_payslip SET ' + field + '=true WHERE id=%s', (slip.id,))
            slip.invalidate_recordset([field])
            before = self._snapshot(slip)
            with self.assertRaises(UserError):
                slip.compute_sheet()
            self.assertEqual(self._snapshot(slip), before)

    def test_missing_absence_outside_contract_does_not_reduce_pay(self):
        slip = self._chilean(exit=1)
        kind = self._type('LEAVECL130')
        self._leave(slip, kind, date(2026, 12, 2), date(2026, 12, 2), unpaid=True)
        # Model the missing generated entry, as in the one-day contract case.
        self.scope['hr.work.entry'].search([
            ('employee_id', '=', slip.employee_id.id),
            ('work_entry_type_id', '=', kind.id)]).write({'state': 'cancelled'})
        lines = slip._get_worked_day_lines_values()
        self.assertEqual(sum(line['number_of_days'] for line in lines
                             if line['work_entry_type_id'] == self.work.id), 1)
