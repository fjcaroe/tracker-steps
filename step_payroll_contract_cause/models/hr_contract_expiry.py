from odoo import _, fields, models
from odoo.exceptions import UserError


class HrContractExpiry(models.TransientModel):
    _name = "step.hr.contract.expiry"
    _description = "Registrar vencimiento del contrato"

    contract_id = fields.Many2one("hr.contract", required=True, readonly=True, ondelete="cascade")
    company_id = fields.Many2one(related="contract_id.company_id")
    cause_id = fields.Many2one("step.hr.termination.cause", string="Causal de finiquito", required=True)

    def action_confirm(self):
        self.ensure_one()
        contract = self.contract_id
        contract.check_access("write")
        if contract.state != "open" and (contract.state != "close" or contract.termination_cause_id):
            raise UserError(_("El contrato ya no está pendiente de registrar su causal de finiquito."))
        vals = {"termination_cause_id": self.cause_id.id}
        if contract.state == "open":
            vals["state"] = "close"
        contract.write(vals)
        return {"type": "ir.actions.act_window_close"}
