from odoo import fields, models

from .tickets import CHANNELS


class HelpdeskConfirm(models.TransientModel):
    _name = "steps.helpdesk.confirm"
    _description = "Confirmación de atención por el equipo de soporte"

    ticket_id = fields.Many2one("helpdesk.ticket", required=True, string="Ticket", ondelete="cascade")
    kind = fields.Selection([
        ("response", "Primera respuesta humana"), ("resolution", "Resolución verificada"),
    ], required=True, string="Registro")
    occurred_at = fields.Datetime("Fecha y hora reales", default=fields.Datetime.now, required=True)
    channel = fields.Selection(CHANNELS, string="Canal de respuesta")
    evidence = fields.Text(string="Evidencia", required=True)

    def action_confirm(self):
        self.ensure_one()
        self.check_access("read")
        self.ticket_id._steps_confirm(self.kind, self.occurred_at, self.evidence, self.channel)
        return {"type": "ir.actions.act_window_close"}
