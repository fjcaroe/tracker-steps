from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError


class HrContract(models.Model):
    _inherit = "hr.contract"

    termination_cause_id = fields.Many2one(
        "step.hr.termination.cause",
        string="Causal de finiquito",
        ondelete="restrict",
        copy=False,
    )

    @api.constrains("termination_cause_id", "company_id")
    def _check_termination_cause_company(self):
        for contract in self:
            company = contract.termination_cause_id.company_id
            if company and company != contract.company_id:
                raise ValidationError(_("La causal debe corresponder a la compañía del contrato."))

    def write(self, vals):
        if vals.get("state") == "close":
            contracts = self.filtered(lambda contract: contract.state != "close")
            if contracts and not vals.get("termination_cause_id"):
                raise UserError(_("Use «Pasar a vencido» y seleccione la causal de finiquito."))
        if "termination_cause_id" in vals and vals["termination_cause_id"]:
            cause = self.env["step.hr.termination.cause"].browse(vals["termination_cause_id"])
            if not cause.active:
                raise ValidationError(_("Seleccione una causal de finiquito activa."))
        if "date_end" in vals:
            # The upstream write can close a running contract when its end date is backdated.
            self = self.with_context(close_contract=False)
        return super().write(vals)

    def _safe_write_for_cron(self, vals, from_cron=False):
        if vals.get("state") == "close":
            # Dates still feed the native expiration warnings and work entry ranges.
            return
        return super()._safe_write_for_cron(vals, from_cron)

    def action_request_expiry(self):
        self.ensure_one()
        self.check_access("write")
        if self.state != "open" and (self.state != "close" or self.termination_cause_id):
            raise UserError(_("El contrato ya no está pendiente de registrar su causal de finiquito."))
        view = self.env.ref("step_payroll_contract_cause.view_contract_expiry_wizard")
        return {
            "type": "ir.actions.act_window",
            "name": _("Registrar causal de finiquito"),
            "res_model": "step.hr.contract.expiry",
            "view_mode": "form",
            "views": [(view.id, "form")],
            "target": "new",
            "context": {"default_contract_id": self.id},
        }
