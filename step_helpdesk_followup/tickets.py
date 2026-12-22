from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError


STAFF = "helpdesk.group_helpdesk_user"
CHANNELS = [
    ("phone", "Teléfono"),
    ("portal", "Portal"),
    ("email", "Correo"),
    ("whatsapp", "WhatsApp"),
    ("other", "Otro canal"),
]
CRITICAL = {"billing", "outage"}
RESOLUTION = {"steps_resolution_at", "steps_resolution_user_id", "steps_resolution_evidence"}
PROTECTED = RESOLUTION | {
    "steps_response_at", "steps_response_user_id", "steps_response_channel",
    "steps_response_evidence", "steps_reopened_at",
}


def elapsed(start, finish):
    """Calendar time from ticket creation. Never infer a deadline or a missing event."""
    if start:
        start = start.replace(microsecond=0)
    if not start or not finish or finish < start:
        return False
    minutes = int((finish - start).total_seconds() // 60)
    if minutes < 1:
        return "< 1 min"
    hours, minutes = divmod(minutes, 60)
    return f"{hours} h {minutes:02d} min" if hours else f"{minutes} min"


class HelpdeskTicket(models.Model):
    _inherit = "helpdesk.ticket"

    steps_intake = fields.Selection(
        CHANNELS, string="Canal de ingreso", copy=False, groups=STAFF,
        help="Registra por dónde llegó el primer aviso. Déjalo vacío si no se conoce.",
    )
    steps_impact = fields.Selection([
        ("billing", "Facturación detenida"), ("outage", "Servicio interrumpido"),
        ("other", "Otra incidencia"), ("improvement", "Mejora"),
    ], string="Impacto", copy=False, groups=STAFF)
    steps_review_requested = fields.Boolean(
        string="Revisión humana pendiente", copy=False, groups=STAFF,
        help="Marca el caso si necesita intervención. Revisa el historial antes de repetir preguntas.",
    )
    steps_response_at = fields.Datetime("Primera respuesta humana", readonly=True, copy=False, groups=STAFF)
    steps_response_user_id = fields.Many2one(
        "res.users", string="Respuesta confirmada por", readonly=True, copy=False, groups=STAFF,
    )
    steps_response_channel = fields.Selection(
        CHANNELS, string="Canal de respuesta", readonly=True, copy=False, groups=STAFF,
    )
    steps_response_evidence = fields.Text("Evidencia de respuesta", readonly=True, copy=False, groups=STAFF)
    steps_resolution_at = fields.Datetime("Resolución verificada", readonly=True, copy=False, groups=STAFF)
    steps_reopened_at = fields.Datetime("Última reapertura", readonly=True, copy=False, groups=STAFF)
    steps_resolution_user_id = fields.Many2one(
        "res.users", string="Resolución verificada por", readonly=True, copy=False, groups=STAFF,
    )
    steps_resolution_evidence = fields.Text("Prueba de solución", readonly=True, copy=False, groups=STAFF)
    steps_age = fields.Char("Tiempo abierto", compute="_compute_steps_times", groups=STAFF)
    steps_response_delay = fields.Char("Hasta la respuesta", compute="_compute_steps_times", groups=STAFF)
    steps_resolution_delay = fields.Char("Hasta la resolución", compute="_compute_steps_times", groups=STAFF)

    @api.depends("create_date", "close_date", "steps_response_at", "steps_resolution_at")
    def _compute_steps_times(self):
        now = fields.Datetime.now()
        for ticket in self:
            ticket.steps_age = elapsed(ticket.create_date, now) if not ticket.close_date else False
            ticket.steps_response_delay = elapsed(ticket.create_date, ticket.steps_response_at)
            ticket.steps_resolution_delay = elapsed(ticket.create_date, ticket.steps_resolution_at)

    @api.onchange("steps_impact")
    def _onchange_steps_impact(self):
        if self.steps_impact in CRITICAL:
            self.priority = "3"

    @api.model_create_multi
    def create(self, vals_list):
        prepared = []
        for vals in vals_list:
            if PROTECTED.intersection(vals) or any(self.env.context.get("default_" + key) for key in PROTECTED):
                raise AccessError(_("Confirma la atención en un ticket ya creado."))
            vals = dict(vals)
            if vals.get("steps_impact", self.env.context.get("default_steps_impact")) in CRITICAL:
                vals["priority"] = "3"
            prepared.append(vals)
        return super().create(prepared)

    def write(self, vals):
        if PROTECTED.intersection(vals):
            raise AccessError(_("Usa el registro de atención para confirmar la respuesta o la resolución."))
        if vals.get("steps_impact") in CRITICAL:
            vals = dict(vals, priority="3")
        elif "priority" in vals and vals["priority"] != "3" and "steps_impact" not in vals:
            if any(ticket.steps_impact in CRITICAL for ticket in self):
                raise UserError(_("Cambia el impacto antes de bajar la prioridad de una interrupción."))
        # Native Helpdesk owns stage transitions, closing dates, notifications and SLA.
        closed = self.filtered("close_date") if "stage_id" in vals or "close_date" in vals else self.browse()
        result = super().write(vals)
        for ticket in closed:
            if not ticket.close_date:
                ticket._steps_reopen()
        return result

    def _steps_reopen(self):
        self.ensure_one()
        # A portal reopening must not require access to internal evidence. Limit the
        # privileged housekeeping to the ticket just reopened by native Helpdesk.
        ticket = self.sudo()
        vals = {"steps_review_requested": True, "steps_reopened_at": fields.Datetime.now()}
        if ticket.steps_resolution_at:
            body = Markup("<p>%s</p><p>%s · %s UTC</p><p>%s</p>") % (
                _("Resolución anterior a la reapertura"), ticket.steps_resolution_user_id.display_name,
                fields.Datetime.to_string(ticket.steps_resolution_at), ticket.steps_resolution_evidence,
            )
            # Odoo's private log already uses the internal mail.mt_note subtype.
            ticket._message_log(body=body)
            vals.update(dict.fromkeys(RESOLUTION, False))
        super(HelpdeskTicket, ticket).write(vals)

    def _steps_check_operator(self):
        self.ensure_one()
        if not self.env.user.has_group(STAFF):
            raise AccessError(_("Este registro está reservado al equipo de soporte."))
        self.check_access("read")
        self.check_access("write")
        if not self.user_id:
            raise UserError(_("Asigna una persona responsable al ticket antes de confirmar la atención."))
        if self.user_id != self.env.user and not self.env.user.has_group("helpdesk.group_helpdesk_manager"):
            raise AccessError(_("Solo el responsable o la jefatura de soporte puede confirmar este registro."))

    def _steps_dialog(self, kind):
        self._steps_check_operator()
        return {
            "type": "ir.actions.act_window",
            "name": _("Registrar primera respuesta") if kind == "response" else _("Verificar resolución"),
            "res_model": "steps.helpdesk.confirm",
            "views": [(self.env.ref("step_helpdesk_followup.confirm_form").id, "form")],
            "target": "new",
            "context": {"default_ticket_id": self.id, "default_kind": kind},
        }

    def action_steps_response(self):
        return self._steps_dialog("response")

    def action_steps_resolution(self):
        return self._steps_dialog("resolution")

    def _steps_confirm(self, kind, when, evidence, channel):
        self._steps_check_operator()
        evidence = (evidence or "").strip()
        if not evidence:
            raise UserError(_("Describe la atención realizada o indica dónde está la evidencia."))
        if not when or not self.create_date or not self.create_date.replace(microsecond=0) <= when <= fields.Datetime.now():
            raise UserError(_("La fecha debe estar entre la creación del ticket y el momento actual."))
        if kind == "response":
            if self.steps_response_at:
                raise UserError(_("La primera respuesta ya está confirmada."))
            if not channel:
                raise UserError(_("Indica el canal por el que se respondió al cliente."))
            vals = {
                "steps_response_at": when,
                "steps_response_channel": channel,
                "steps_response_user_id": self.env.uid,
                "steps_response_evidence": evidence,
            }
        elif kind == "resolution":
            if self.steps_reopened_at and when < self.steps_reopened_at:
                raise UserError(_("La verificación debe corresponder a la última reapertura del caso."))
            if not self.steps_response_at or when < self.steps_response_at:
                raise UserError(_("Verifica primero la respuesta humana y el orden de las fechas."))
            if self.steps_resolution_at:
                raise UserError(_("La resolución ya está verificada."))
            if self.steps_review_requested:
                raise UserError(_("Completa la revisión humana pendiente antes de verificar la resolución."))
            vals = {
                "steps_resolution_at": when,
                "steps_resolution_user_id": self.env.uid,
                "steps_resolution_evidence": evidence,
            }
        else:
            raise UserError(_("Elige el tipo de registro."))
        return super().write(vals)
