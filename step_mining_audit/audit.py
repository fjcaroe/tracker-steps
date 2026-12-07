from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError


class MiningAuditCriterion(models.Model):
    _name = "step.mining.audit.criterion"
    _description = "Criterio de auditoría de bodega"
    _order = "sequence, id"

    sequence = fields.Integer()
    name = fields.Char(required=True, translate=True)
    requirement = fields.Text(required=True, translate=True)
    source = fields.Char(string="Registros de referencia")


class MiningAudit(models.Model):
    _name = "step.mining.audit"
    _description = "Auditoría de bodega minera"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "date desc, id desc"
    _check_company_auto = True

    name = fields.Char(string="Referencia", required=True, copy=False, default=lambda self: _("Nueva"))
    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company, index=True)
    warehouse_id = fields.Many2one("stock.warehouse", string="Bodega o CUS", required=True, check_company=True)
    date = fields.Date(string="Fecha", required=True, default=fields.Date.context_today)
    shift = fields.Selection([("day", "Día"), ("night", "Noche"), ("both", "Ambos")], string="Turno", required=True)
    kind = fields.Selection([("monthly","Mensual"),("extraordinary","Extraordinaria")],
                            string="Tipo", required=True, default="monthly")
    scope = fields.Text(string="Alcance y motivo", required=True)
    auditor_id = fields.Many2one("res.users", string="Auditor de Prevención", required=True,
                                 default=lambda self: self.env.user, tracking=True)
    logistics_id = fields.Many2one("res.users", string="Jefe de Logística", required=True)
    contract_manager_id = fields.Many2one("res.users", string="Administrador de contrato", required=True)
    line_ids = fields.One2many("step.mining.audit.line", "audit_id", string="Lista de verificación", copy=False)
    finding_ids = fields.One2many("step.mining.audit.finding", "audit_id", string="Hallazgos F07", copy=False)
    opening_notes = fields.Text(string="Reunión de apertura")
    logistics_notified = fields.Boolean(string="Planificación comunicada a Logística")
    closing_notes = fields.Text(string="Reunión de cierre")
    report_notes = fields.Text(string="Conclusiones del informe")
    acknowledged_by_id = fields.Many2one("res.users", string="Validación de jefatura", readonly=True, copy=False)
    state = fields.Selection(
        [("draft", "Planificación"), ("active", "Ejecución"), ("follow_up", "Seguimiento"), ("done", "Cerrada")],
        default="draft", required=True, copy=False, tracking=True,
    )

    @api.model_create_multi
    def create(self, vals_list):
        criteria = self.env["step.mining.audit.criterion"].search([])
        for vals in vals_list:
            if vals.get("state", "draft") != "draft":
                raise UserError(_("Inicie la auditoría en planificación."))
            if vals.get("name", _("Nueva")) == _("Nueva"):
                vals["name"] = self.env["ir.sequence"].next_by_code("step.mining.audit")
            vals.pop("line_ids", None)
        audits = super().create(vals_list)
        for audit in audits:
            self.env["step.mining.audit.line"].sudo().create([{
                "audit_id": audit.id, "criterion_id": criterion.id, "title": criterion.name,
                "requirement": criterion.requirement, "source": criterion.source,
            } for criterion in criteria])
        return audits

    def write(self, vals):
        self._ensure_editable()
        for audit in self:
            audit._check_auditor()
            if audit.state != "draft" and {"date", "shift", "warehouse_id", "company_id",
                                           "kind", "scope", "auditor_id", "logistics_id",
                                           "contract_manager_id", "line_ids"} & vals.keys():
                # Inline checklist edits use update commands exclusively during execution.
                if not (audit.state == "active" and set(vals) == {"line_ids"}
                        and all(command[0] == fields.Command.UPDATE for command in vals["line_ids"])):
                    raise UserError(_("La planificación se conserva después del inicio."))
            if audit.state == "follow_up" and {"closing_notes", "report_notes", "finding_ids"} & vals.keys():
                raise UserError(_("El informe emitido se conserva para el seguimiento."))
        if {"state", "acknowledged_by_id"} & vals.keys():
            raise UserError(_("Use los botones del flujo para actualizar el estado."))
        return super().write(vals)

    def _ensure_editable(self):
        if any(audit.state == "done" for audit in self):
            raise UserError(_("El informe cerrado se conserva para consulta."))

    @api.ondelete(at_uninstall=False)
    def _unlink_draft(self):
        if self.filtered(lambda audit: audit.state != "draft"):
            raise UserError(_("Conserve las auditorías que ya iniciaron."))

    def _check_assignees(self):
        for audit in self:
            if any(user.share or audit.company_id not in user.company_ids for user in (
                    audit.auditor_id, audit.logistics_id, audit.contract_manager_id)):
                raise ValidationError(_("Asigne usuarios internos habilitados para la empresa de la bodega."))

    @api.constrains("auditor_id", "logistics_id", "contract_manager_id", "company_id")
    def _validate_assignees(self):
        self._check_assignees()

    def _check_auditor(self):
        if self.env.user != self.auditor_id and not self.env.user.has_group("step_mining_audit.group_audit_manager"):
            raise AccessError(_("El auditor asignado o un responsable de auditoría debe realizar esta acción."))

    def action_start(self):
        self.ensure_one()
        self._check_auditor()
        if self.state != "draft" or not self.logistics_notified or not self.opening_notes:
            raise UserError(_("Registre la comunicación a Logística y la reunión de apertura."))
        return super().write({"state": "active"})

    def action_issue_report(self):
        self.ensure_one()
        self._check_auditor()
        if self.state != "active" or not self.closing_notes or not self.report_notes:
            raise UserError(_("Registre la reunión de cierre y las conclusiones del informe."))
        if not self.line_ids or self.line_ids.filtered(lambda line: not line.result or not line.evidence):
            raise UserError(_("Complete y respalde cada criterio evaluado, incluido No aplica."))
        failed = self.line_ids.filtered(lambda line: line.result == "no")
        if failed - self.finding_ids.line_id:
            raise UserError(_("Registre un hallazgo F07 para cada criterio no conforme."))
        return super().write({"state": "follow_up"})

    def action_print_report(self):
        self.ensure_one()
        self.check_access("read")
        if self.state not in ("follow_up", "done"):
            raise UserError(_("Emita el informe antes de imprimirlo."))
        return self.env.ref("step_mining_audit.action_audit_report").report_action(self, config=False)

    def action_acknowledge(self):
        self.ensure_one()
        if self.state != "follow_up" or self.env.user != self.contract_manager_id:
            raise AccessError(_("El administrador del contrato asignado valida el informe en seguimiento."))
        self.check_access("read")
        return super(MiningAudit, self.sudo()).write({"acknowledged_by_id": self.env.uid})

    def action_close(self):
        self.ensure_one()
        self._check_auditor()
        if self.state != "follow_up" or not self.acknowledged_by_id or self.finding_ids.filtered(
                lambda finding: finding.state != "verified"):
            raise UserError(_("Requiere validación de jefatura y efectividad verificada de cada hallazgo."))
        return super().write({"state": "done"})


class MiningAuditLine(models.Model):
    _name = "step.mining.audit.line"
    _description = "Evaluación de un criterio"
    _order = "id"

    audit_id = fields.Many2one("step.mining.audit", required=True, ondelete="cascade", index=True)
    criterion_id = fields.Many2one("step.mining.audit.criterion", required=True, ondelete="restrict")
    title = fields.Char(string="Área", required=True)
    requirement = fields.Text(string="Criterio", required=True)
    source = fields.Char(string="Registro")
    result = fields.Selection([("yes","Sí"),("no","No"),("na","No aplica")], string="Resultado")
    evidence = fields.Text(string="Evidencia o justificación")

    _sql_constraints = [("one_criterion", "unique(audit_id, criterion_id)", "El criterio ya existe en la auditoría.")]

    def write(self, vals):
        for line in self:
            line.audit_id._check_auditor()
        if set(vals) - {"result", "evidence"} or any(line.audit_id.state != "active" for line in self):
            raise UserError(_("Registre resultados y evidencia durante la ejecución de la lista."))
        return super().write(vals)


class MiningAuditFinding(models.Model):
    _name = "step.mining.audit.finding"
    _description = "Hallazgo y acción correctiva F07"
    _rec_name = "description"
    _order = "due_date, id"

    audit_id = fields.Many2one("step.mining.audit", string="Auditoría", required=True, ondelete="cascade", index=True)
    line_id = fields.Many2one("step.mining.audit.line", string="Criterio", required=True, ondelete="restrict")
    severity = fields.Selection([("critical","Crítico"),("major","Mayor"),("minor","Menor")],
                                string="Clasificación", required=True)
    description = fields.Text(string="Descripción", required=True)
    cause = fields.Text(string="Causa", required=True)
    evidence = fields.Text(string="Evidencia del hallazgo", required=True)
    action_plan = fields.Text(string="Acción correctiva", required=True)
    responsible_id = fields.Many2one("res.users", string="Responsable", required=True)
    due_date = fields.Date(string="Plazo", required=True)
    stop_record = fields.Text(string="Detención de actividad y aviso a Jefatura y Prevención")
    completed_evidence = fields.Text(string="Evidencia de ejecución")
    effectiveness = fields.Text(string="Verificación de efectividad")
    verified_by_id = fields.Many2one("res.users", string="Verificado por", readonly=True, copy=False)
    verified_date = fields.Date(string="Fecha verificación", readonly=True, copy=False)
    state = fields.Selection([("open","Abierto"),("corrected","Corregido"),("verified","Verificado")],
                             string="Estado", required=True, default="open", copy=False)

    @api.constrains("line_id", "audit_id", "responsible_id", "severity", "stop_record")
    def _check_scope(self):
        for finding in self:
            if finding.line_id.audit_id != finding.audit_id or (
                    finding.responsible_id.share or finding.audit_id.company_id not in finding.responsible_id.company_ids):
                raise ValidationError(_("Use un criterio y una persona de la misma auditoría y empresa."))
            if finding.severity == "critical" and not (finding.stop_record or "").strip():
                raise ValidationError(_("Para un riesgo crítico registre la detención y a quién se avisó."))

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            audit = self.env["step.mining.audit"].browse(vals.get("audit_id"))
            audit._check_auditor()
            if audit.state != "active" or vals.get("state", "open") != "open" or vals.get("verified_by_id"):
                raise UserError(_("Registre los hallazgos abiertos durante la ejecución."))
        return super().create(vals_list)

    def write(self, vals):
        if {"state", "verified_by_id", "verified_date", "audit_id"} & vals.keys():
            raise UserError(_("Actualice el hallazgo mediante el flujo de seguimiento."))
        for finding in self:
            if finding.state == "verified" or finding.audit_id.state == "done":
                raise UserError(_("Un hallazgo verificado se conserva para consulta."))
            if set(vals) - {"completed_evidence", "effectiveness"}:
                finding.audit_id._check_auditor()
                if finding.audit_id.state != "active":
                    raise UserError(_("El informe emitido conserva la clasificación, el responsable y el plazo."))
            if "effectiveness" in vals:
                finding.audit_id._check_auditor()
            if "completed_evidence" in vals and finding.responsible_id != self.env.user:
                raise AccessError(_("La evidencia de ejecución corresponde al responsable de la corrección."))
        return super().write(vals)

    def action_corrected(self):
        self.ensure_one()
        if self.responsible_id != self.env.user or self.state != "open" or not self.completed_evidence:
            raise UserError(_("El responsable debe registrar la evidencia antes de marcar la corrección."))
        return super().write({"state": "corrected"})

    def action_verify(self):
        self.ensure_one()
        self.audit_id._check_auditor()
        if self.state != "corrected" or not self.effectiveness or self.responsible_id == self.env.user:
            raise UserError(_("Una persona distinta del responsable debe verificar la efectividad de la corrección."))
        return super().write({"state": "verified", "verified_by_id": self.env.uid,
                              "verified_date": fields.Date.context_today(self)})

    @api.ondelete(at_uninstall=False)
    def _unlink_unreported(self):
        if any(finding.audit_id.state != "active" or finding.state != "open" for finding in self):
            raise UserError(_("Conserve el hallazgo reportado o en seguimiento."))
