from odoo import _, api, models
from odoo.exceptions import ValidationError


class HrLeave(models.Model):
    _inherit = "hr.leave"

    @api.constrains("employee_id", "request_date_from", "request_date_to")
    def _check_payroll_personal_time_contract(self):
        if not self.env.context.get("step_payroll_require_active_contract"):
            return
        contracts = self.env["hr.contract"]
        for leave in self:
            employee = leave.employee_id
            start = leave.request_date_from
            end = leave.request_date_to or start
            if not employee or not start:
                continue
            latest = contracts.search([
                ("employee_id", "=", employee.id),
                ("company_id", "=", employee.company_id.id),
                ("state", "=", "open"),
                ("date_start", "<=", start),
                "|", ("date_end", "=", False), ("date_end", ">=", end),
            ], order="date_start desc, id desc", limit=1)
            if not latest:
                raise ValidationError(_(
                    "El empleado seleccionado necesita un contrato vigente que cubra todas las fechas del tiempo personal."
                ))
