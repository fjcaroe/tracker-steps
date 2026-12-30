from datetime import datetime, time, timedelta

from odoo import Command, fields, models, _
from odoo.exceptions import UserError

LATE_CODE = "LEAVECL131"


class HrPayslip(models.Model):
    _inherit = "hr.payslip"

    def compute_sheet(self):
        try:
            with self.env.cr.savepoint(flush=False):
                normal = self._step_attendance_refresh_access(write=True, sources=True)
                normal._step_refresh_current_worked_days()
                result = super(HrPayslip, normal).compute_sheet()
                normal.env.flush_all()
                return result
        except Exception:
            self.env.cr.clear()
            raise

    def _step_attendance_refresh_access(self, write=False, sources=False):
        """Authorize complete original rows before any provider calculation.

        SQL collects physical identities only. It never supplies payroll values
        or grants access to a row hidden by the caller's normal record rules.
        No dependency on an Enterprise-only payroll helper is introduced.
        """
        normal = self.sudo(False)
        normal.check_access('write' if write else 'read')
        names = ['state', 'struct_id', 'contract_id', 'employee_id', 'company_id',
                 'date_from', 'date_to', 'worked_days_line_ids']
        names += [name for name in ('paid', 'step_history_locked') if name in normal._fields]
        normal.check_field_access_rights('read', names)
        for slip in normal:
            original = slip if type(slip.id) is int else slip._origin
            if original and type(original.id) is int:
                original.check_access('read')
                original.check_field_access_rights('read', names)
                if (original.state not in ('draft', 'verify')
                        or 'paid' in original._fields and original.paid
                        or 'step_history_locked' in original._fields and original.step_history_locked):
                    raise UserError(_('Closed payroll history cannot be recalculated.'))
        # Inspect every selected state before even flushing source identities.
        for slip in normal:
            slip.struct_id.check_access('read')
            slip.struct_id.check_field_access_rights('read', ['name'])
            if slip.struct_id.name != 'Nómina Chile':
                continue
            if write and type(slip.id) is not int:
                raise UserError(_('Save the real draft payslip before calculating contract days.'))
            contract = slip.contract_id
            contract.check_access('read')
            contract.check_field_access_rights('read', ['date_start', 'date_end', 'wage', 'wage_type',
                'employee_id', 'company_id', 'resource_calendar_id'])
            slip.employee_id.check_access('read')
            if type(slip.id) is int:
                days = normal.env['hr.payslip.worked_days']
                days.check_access('read')
                days.check_field_access_rights('read', ['payslip_id', 'sequence', 'work_entry_type_id',
                    'number_of_days', 'number_of_hours', 'amount'])
                if write:
                    days.check_access('write')
                    days.check_field_access_rights('write', ['number_of_days', 'number_of_hours', 'amount'])
                days.flush_model(['payslip_id', 'work_entry_type_id'])
                normal.env.cr.execute('SELECT id,work_entry_type_id FROM hr_payslip_worked_days WHERE payslip_id=%s', (slip.id,))
                rows = normal.env.cr.fetchall()
                complete = days.browse([row[0] for row in rows])
                complete.check_access('write' if write else 'read')
                types = normal.env['hr.work.entry.type'].browse([row[1] for row in rows if row[1]])
                types.check_access('read')
                types.check_field_access_rights('read', ['code', 'sequence', 'is_leave', 'active'])
            if sources and type(slip.employee_id.id) is int and slip.date_from and slip.date_to:
                slip._step_attendance_refresh_source_access()
        return normal

    def _step_attendance_refresh_source_access(self):
        self.ensure_one()
        normal = self.sudo(False)
        entries, leaves, leave_types, types = (normal.env[name] for name in
            ('hr.work.entry', 'hr.leave', 'hr.leave.type', 'hr.work.entry.type'))
        for records, names in ((entries, ['employee_id', 'contract_id', 'company_id', 'work_entry_type_id',
                    'date_start', 'date_stop', 'state', 'duration']),
                (leaves, ['employee_id', 'holiday_status_id', 'state', 'date_from', 'date_to']),
                (leave_types, ['unpaid', 'work_entry_type_id']),
                (types, ['code', 'is_leave', 'active', 'sequence'])):
            records.check_access('read')
            records.check_field_access_rights('read', names)
        start = datetime.combine(fields.Date.to_date(normal.date_from), time.min)
        stop = datetime.combine(fields.Date.to_date(normal.date_to), time.max)
        entry_start, entry_stop = start, stop
        if hasattr(normal.contract_id, '_payroll_period_bounds') and normal.contract_id.resource_calendar_id:
            left, right = normal.contract_id._payroll_period_bounds(normal.date_from, normal.date_to)
            entry_start, entry_stop = min(start, left), max(stop, right)
        entries.flush_model(['employee_id', 'work_entry_type_id', 'date_start', 'date_stop', 'state'])
        normal.env.cr.execute("SELECT e.id,e.work_entry_type_id FROM hr_work_entry e "
            "LEFT JOIN hr_work_entry_type t ON t.id=e.work_entry_type_id WHERE e.employee_id=%s "
            "AND (e.contract_id=%s OR t.code=%s) AND e.state!='cancelled' AND e.date_start<=%s AND e.date_stop>=%s",
            (normal.employee_id.id, normal.contract_id.id, LATE_CODE, entry_stop, entry_start))
        work_rows = normal.env.cr.fetchall()
        entries.browse([row[0] for row in work_rows]).check_access('read')
        type_ids = {row[1] for row in work_rows if row[1]}
        if type(normal.id) is int:
            normal.env['hr.payslip.worked_days'].flush_model(['payslip_id', 'work_entry_type_id'])
            normal.env.cr.execute('SELECT work_entry_type_id FROM hr_payslip_worked_days WHERE payslip_id=%s', (normal.id,))
            type_ids.update(row[0] for row in normal.env.cr.fetchall() if row[0])
        types.browse(sorted(type_ids)).check_access('read')
        leaves.flush_model(['employee_id', 'holiday_status_id', 'state', 'date_from', 'date_to'])
        normal.env.cr.execute("SELECT id,holiday_status_id FROM hr_leave WHERE employee_id=%s AND state='validate' "
            'AND date_from<=%s AND date_to>=%s', (normal.employee_id.id, stop, start))
        leave_rows = normal.env.cr.fetchall()
        leaves.browse([row[0] for row in leave_rows]).check_access('read')
        masters = leave_types.browse([row[1] for row in leave_rows if row[1]])
        masters.check_access('read')
        masters.work_entry_type_id.check_access('read')
        leave_types.flush_model(['unpaid', 'work_entry_type_id'] + (['active'] if 'active' in leave_types._fields else []))
        types.flush_model(['code'])
        active = " AND l.active" if 'active' in leave_types._fields and normal.env.context.get('active_test', True) else ''
        normal.env.cr.execute('SELECT l.id FROM hr_leave_type l JOIN hr_work_entry_type t ON t.id=l.work_entry_type_id '
            "WHERE l.unpaid AND t.code='LEAVECL130' AND t.id=ANY(%s)" + active, (sorted(type_ids),))
        leave_types.browse([row[0] for row in normal.env.cr.fetchall()]).check_access('read')

    def _step_refresh_current_worked_days(self):
        # Admission of every selected record precedes the first refresh.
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
