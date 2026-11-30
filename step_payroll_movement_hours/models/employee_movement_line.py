from odoo import api, models


class HrEmployeeMovementLine(models.Model):
    _inherit = "hr.employee.movement.line"

    @api.model_create_multi
    def create(self, vals_list):
        # The form omits the read-only amount. The native computation must
        # supply it before insertion because the database requires a value.
        vals_list = [
            dict(vals, amount=self.new(vals).amount)
            if "amount" not in vals and float(vals.get("hours") or 0) > 0
            else vals
            for vals in vals_list
        ]
        return super().create(vals_list)
