from datetime import date

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError


FIRST_SSP_DATE = date(2025, 8, 1)


class HrContract(models.Model):
    _inherit = "hr.contract"

    step_ssp = fields.Selection(
        [("yes", "Si"), ("no", "No")], string="SSP", tracking=True,
        help="Condición de incorporación al Seguro Social Previsional. "
             "Registre el antecedente previsional del trabajador.",
    )
    step_ssp_date = fields.Date(
        string="Fecha SSP", tracking=True,
        help="Fecha original de incorporación. Compruebe el antecedente "
             "previsional si el trabajador estuvo incorporado antes de este contrato.",
    )

    @api.onchange("step_ssp", "employee_id")
    def _onchange_step_ssp(self):
        if self.step_ssp != "yes":
            self.step_ssp_date = False
        elif not self.step_ssp_date and self.date_start:
            previous = self.search([
                ("employee_id", "=", self.employee_id.id),
                ("company_id", "=", self.company_id.id),
                ("step_ssp", "=", "yes"), ("step_ssp_date", "!=", False),
                ("id", "!=", self._origin.id or 0),
            ], order="step_ssp_date, id", limit=1) if self.employee_id else self.browse()
            self.step_ssp_date = previous.step_ssp_date or max(
                self.date_start, FIRST_SSP_DATE)

    @api.constrains("step_ssp", "step_ssp_date")
    def _check_step_ssp(self):
        for contract in self:
            if contract.step_ssp == "yes" and not contract.step_ssp_date:
                raise ValidationError(_("Indique la fecha original de incorporación al SSP."))
            if contract.step_ssp_date and contract.step_ssp_date < FIRST_SSP_DATE:
                raise ValidationError(_("La fecha SSP no puede ser anterior al 01/08/2025."))
            if contract.step_ssp != "yes" and contract.step_ssp_date:
                raise ValidationError(_("La fecha SSP requiere seleccionar Si en SSP."))
