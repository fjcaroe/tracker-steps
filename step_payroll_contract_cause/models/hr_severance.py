from odoo import models


class HrSeverance(models.Model):
    _inherit = "hr.severance"

    def action_close(self):
        for severance in self.filtered(lambda record: record.state == "accounted"):
            contract = severance.contract_id
            if contract.state != "close":
                contract.write({
                    "state": "close",
                    "termination_cause_id": severance.causal_id.id,
                })
        return super().action_close()
