from datetime import datetime, time, timedelta

from odoo import Command, fields, models, _
from odoo.exceptions import UserError


class HrPayslip(models.Model):
    _inherit = "hr.payslip"

    def _step_compute_contract_days_sheet(self):
        # Admission of the entire batch (including source ACLs and historical
        # locks) runs in step_hr_contract_days before this atomic operation.
        if any(slip.move_id.state == "posted" for slip in self):
            raise UserError(_("No se puede recalcular una liquidación con un asiento publicado."))
        slips = self.filtered(lambda slip: slip.struct_id.name == "Nómina Chile")
        days = self.env["hr.payslip.worked_days"]
        if slips:
            days.check_access("create")
            days.check_access("unlink")
            slips.worked_days_line_ids.check_access("unlink")
        for slip in slips:
            # Read the current native entries without regenerating attendance,
            # altering the approved leave or replacing any payroll inputs.
            values = slip._get_worked_day_lines()
            keys = ("sequence", "work_entry_type_id", "number_of_days", "number_of_hours", "amount")
            def signature(rows):
                return sorted(tuple(row.get(key, 0) for key in keys) for row in rows)
            old = [dict(sequence=line.sequence, work_entry_type_id=line.work_entry_type_id.id,
                        number_of_days=line.number_of_days, number_of_hours=line.number_of_hours,
                        amount=line.amount) for line in slip.worked_days_line_ids]
            if signature(values) != signature(old):
                slip.write({"worked_days_line_ids": [Command.clear()] +
                            [Command.create(value) for value in values]})
        return super()._step_compute_contract_days_sheet()

    def _get_worked_day_lines_values(self, domain=None):
        lines = super()._get_worked_day_lines_values(domain=domain)
        if self.struct_id.name != "Nómina Chile" or self.contract_id.wage_type != "monthly" or domain:
            return lines
        # A leave approved after a contract ended can lack generated work
        # entries. The existing unpaid master, never its label, identifies it.
        first = max(self.date_from, self.contract_id.date_start)
        last = min(self.date_to, self.contract_id.date_end or self.date_to)
        if first > last:
            return lines
        leaves = self.env["hr.leave"].search([
            ("employee_id", "=", self.employee_id.id), ("state", "=", "validate"),
            ("holiday_status_id.unpaid", "=", True),
            ("holiday_status_id.work_entry_type_id.code", "in", ["FALT", "LEAVECL130"]),
            ("date_from", "<=", datetime.combine(last + timedelta(days=1), time.min)),
            ("date_to", ">=", datetime.combine(first, time.min)),
        ])
        types = self.env["hr.work.entry.type"]
        present = {line["work_entry_type_id"] for line in lines}
        missing = {}
        zone = self.contract_id.resource_calendar_id.tz or "America/Santiago"
        for leave in leaves:
            kind = leave.holiday_status_id.work_entry_type_id
            if not kind.active or kind.id in present:
                continue
            start = max(first, fields.Datetime.context_timestamp(leave.with_context(tz=zone), leave.date_from).date())
            stop = min(last, fields.Datetime.context_timestamp(leave.with_context(tz=zone), leave.date_to).date())
            dates = missing.setdefault(kind.id, set())
            while start <= stop:
                if kind.code != "FALT" or leave._calculate_business_days_excluding_holidays(start, start, self.employee_id):
                    dates.add(start)
                start += timedelta(days=1)
        added = 0.0
        for ident, dates in missing.items():
            if not dates:
                continue
            kind = types.browse(ident)
            count = float(len(dates))
            lines.append(dict(sequence=kind.sequence, work_entry_type_id=ident,
                              number_of_days=count, number_of_hours=count * 8, amount=0.0))
            added += count
        if added:
            for line in lines:
                if types.browse(line["work_entry_type_id"]).code == "WORK100":
                    before = line.get("number_of_days", 0.0)
                    after = max(before - added, 0.0)
                    amount = line.get("amount", 0.0)
                    line.update(number_of_days=after, number_of_hours=after * 8,
                                amount=amount * after / before if before else 0.0)
            before = [dict(line) for line in lines]
            lines = self._step_monthly_absence_days(lines)
            if lines != before:
                lines = self._step_deduct_late_hours(lines)
        return lines
