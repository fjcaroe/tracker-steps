from odoo import fields, models


class ResCompany(models.Model):
    _inherit = 'res.company'

    step_task_hide_mobile_reports = fields.Boolean(
        string='Ocultar informes en Task móvil',
        help='Los informes de esta empresa se consultan en la consola Task de Odoo.',
    )
