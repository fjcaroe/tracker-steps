from odoo import fields, models


class ResCompany(models.Model):
    _inherit = "res.company"

    step_mining_company = fields.Boolean(string="Compañía de minería")


class HrEmployee(models.Model):
    _inherit = "hr.employee"

    step_mining_company = fields.Boolean(related="company_id.step_mining_company")
    step_mining_license_class = fields.Char(string="Tipo de licencia", groups="hr.group_hr_user", copy=False)
    step_mining_license_number = fields.Char(string="Número de licencia", groups="hr.group_hr_user", copy=False)
    step_mining_license_expiry = fields.Date(string="Vencimiento", groups="hr.group_hr_user", copy=False)
    step_mining_operator = fields.Boolean(string="Operador de maquinaria", groups="hr.group_hr_user", copy=False)
    step_mining_driver = fields.Boolean(string="Chofer", groups="hr.group_hr_user", copy=False)
