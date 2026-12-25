from odoo import models


class IrHttp(models.AbstractModel):
    _inherit = "ir.http"

    def session_info(self):
        result = super().session_info()
        if self.env.user.has_group("base.group_user"):
            companies = self.env.user.company_ids.sudo()
            result["steps_erp_profiles"] = {
                company.id: company.steps_erp_profile
                for company in companies if company.steps_erp_profile
            }
        return result
