from odoo import _, api, fields, models
from odoo.exceptions import AccessError, ValidationError
from odoo.tools import is_html_empty


_ISSUED = "nursery_issued"
_SKIPPED = "nursery_not_done"
_VERIFIED_NO = "nursery_validated_no"
_EXTRA_STATES = {_ISSUED, _SKIPPED, _VERIFIED_NO}
_REPORT_FIELDS = {"step_nursery_result", "step_nursery_feedback", "step_nursery_evidence",
                  "step_nursery_evidence_name"}
_REVIEW_FIELDS = {"step_nursery_validation_note"}
_SIGNED = {"step_nursery_%s_%s" % (step, suffix)
           for step in ("issued", "reported", "validated") for suffix in ("by", "at")}
_DRAFT_FIELDS = {"step_nursery_document", "step_nursery_document_name", "step_nursery_workorder_id"}
_OPERATOR = "step_nursery_operations.group_nursery_operator"
_MANAGER = "step_nursery_operations.group_nursery_manager"


class NurseryAdvisory(models.Model):
    _inherit = "step.agriculture.advisory"

    # Legacy agricultural visits keep their original scope and workflow.
    step_nursery_company_id = fields.Many2one("res.company", string="Empresa del vivero", index=True, ondelete="restrict")
    step_nursery_workorder_id = fields.Many2one("mrp.workorder", string="Orden de trabajo", copy=False,
                                               index=True, ondelete="restrict")
    state = fields.Selection(selection_add=[
        (_ISSUED, "Emitida"), ("status2",), (_SKIPPED, "No realizada"), ("status3",),
        (_VERIFIED_NO, "No realizada y validada"),
    ], ondelete={key: "set default" for key in _EXTRA_STATES})
    step_nursery_document = fields.Binary(string="Documento del asesor", attachment=True, copy=False)
    step_nursery_document_name = fields.Char(string="Archivo del asesor", copy=False)
    step_nursery_result = fields.Selection([("done", "Realizada"), ("not_done", "No realizada")],
                                           string="Resultado informado", copy=False)
    step_nursery_feedback = fields.Text(string="Comentario o motivo", copy=False)
    step_nursery_evidence = fields.Binary(string="Evidencia de terreno", attachment=True, copy=False)
    step_nursery_evidence_name = fields.Char(string="Archivo de evidencia", copy=False)
    step_nursery_validation_note = fields.Text(string="Comentario de jefatura", copy=False)
    step_nursery_issued_by = fields.Many2one("res.users", string="Emitida por", readonly=True, copy=False, ondelete="restrict")
    step_nursery_reported_by = fields.Many2one("res.users", string="Informada por", readonly=True, copy=False, ondelete="restrict")
    step_nursery_validated_by = fields.Many2one("res.users", string="Validada por", readonly=True, copy=False, ondelete="restrict")
    step_nursery_issued_at = fields.Datetime(string="Emisión", readonly=True, copy=False)
    step_nursery_reported_at = fields.Datetime(string="Respuesta", readonly=True, copy=False)
    step_nursery_validated_at = fields.Datetime(string="Validación", readonly=True, copy=False)
    step_nursery_can_report = fields.Boolean(compute="_compute_nursery_role")
    step_nursery_can_validate = fields.Boolean(compute="_compute_nursery_role")

    def _nursery_public_staff(self):
        self.ensure_one()
        # Keep the original employee links. Operators only need the public directory,
        # with the current user's company rules and no prefetch of payroll fields.
        directory = self.env["hr.employee.public"].with_context(prefetch_fields=False)
        return (directory.browse(self.responsable_de_ejecutar_id.ids),
                directory.browse(self.aprobador_id.ids))

    @api.depends_context("company", "uid")
    @api.depends("state", "step_nursery_company_id", "responsable_de_ejecutar_id.user_id",
                 "aprobador_id.user_id", "step_nursery_reported_by")
    def _compute_nursery_role(self):
        user = self.env.user
        for doc in self:
            active = doc.step_nursery_company_id == self.env.company
            worker, reviewer = doc._nursery_public_staff()
            doc.step_nursery_can_report = (
                active and doc.state == _ISSUED and user.has_group(_OPERATOR)
                and worker.user_id == user
            )
            doc.step_nursery_can_validate = (
                active and doc.state in ("status2", _SKIPPED) and user.has_group(_MANAGER)
                and reviewer.user_id == user and doc.step_nursery_reported_by != user
            )

    def _lock_nursery_advisory(self):
        records = self.filtered("step_nursery_company_id")
        if not records:
            return
        records.check_access("write")
        if not self.env.user.has_group(_OPERATOR) or records.step_nursery_company_id != self.env.company:
            raise AccessError(_("Abra las recomendaciones del vivero en la empresa activa."))
        self.env.cr.execute("SELECT id FROM step_agriculture_advisory WHERE id IN %s ORDER BY id FOR UPDATE",
                            (tuple(records.ids),))
        records.invalidate_recordset()

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            company = vals.get("step_nursery_company_id", self.env.context.get("default_step_nursery_company_id"))
            if company and (company != self.env.company.id or not self.env.user.has_group(_OPERATOR)):
                raise AccessError(_("La recomendación requiere acceso al vivero de la empresa activa."))
        docs = super().create(vals_list)
        for doc in docs:
            if doc.step_nursery_company_id:
                if (doc.state != "status1" or doc.step_nursery_company_id != self.env.company
                        or any(doc[key] for key in _SIGNED | _REPORT_FIELDS | _REVIEW_FIELDS)):
                    raise ValidationError(_("Inicie la recomendación en borrador y sin respuestas ni validaciones."))
            elif doc.state in _EXTRA_STATES or any(doc[key] for key in _DRAFT_FIELDS | _SIGNED | _REPORT_FIELDS | _REVIEW_FIELDS):
                raise ValidationError(_("Use la opción de recomendaciones de vivero para estos datos."))
        return docs

    @api.constrains("step_nursery_company_id", "step_nursery_workorder_id", "nombre_asesor_id",
                    "responsable_de_ejecutar_id", "aprobador_id")
    def _check_nursery_advisory_scope(self):
        for doc in self.filtered("step_nursery_company_id"):
            company, order = doc.step_nursery_company_id, doc.step_nursery_workorder_id
            partner = doc.nombre_asesor_id
            if partner and partner.company_id and partner.company_id != company:
                raise ValidationError(_("Seleccione un asesor de la empresa o un contacto compartido."))
            if order:
                order.check_access("read")
                if order.company_id != company or not order.step_is_nursery_manufacturing:
                    raise ValidationError(_("Seleccione una OT de vivero de la empresa."))
            for employee in doc._nursery_public_staff():
                if employee and employee.company_id != company:
                    raise ValidationError(_("Seleccione trabajadores de la empresa de la recomendación."))

    def write(self, vals):
        if "step_nursery_company_id" in vals and any(
                doc.step_nursery_company_id.id != vals["step_nursery_company_id"] for doc in self):
            raise ValidationError(_("La empresa y el tipo de asesoría se conservan desde su creación."))
        if vals.get("state") in _EXTRA_STATES or vals.keys() & _SIGNED:
            raise ValidationError(_("Utilice las acciones de la recomendación para registrar el avance."))
        self._lock_nursery_advisory()
        for doc in self:
            if not doc.step_nursery_company_id:
                if vals.keys() & (_REPORT_FIELDS | _REVIEW_FIELDS | _DRAFT_FIELDS):
                    raise ValidationError(_("Estos campos corresponden a recomendaciones de vivero."))
                continue
            if "state" in vals:
                raise ValidationError(_("Utilice los botones de emisión, respuesta y validación."))
            if doc.state == "status1":
                if vals.keys() & (_REPORT_FIELDS | _REVIEW_FIELDS):
                    raise ValidationError(_("Primero emita la recomendación."))
            elif doc.step_nursery_can_report and vals.keys() <= _REPORT_FIELDS:
                continue
            elif doc.step_nursery_can_validate and vals.keys() <= _REVIEW_FIELDS:
                continue
            else:
                raise AccessError(_("Respete la instrucción original y el responsable asignado a cada paso."))
        return super().write(vals)

    def _check_nursery_step(self, states):
        self.ensure_one()
        if not self.step_nursery_company_id:
            raise ValidationError(_("Seleccione una recomendación de vivero."))
        self._lock_nursery_advisory()
        if self.state not in states or not self.active:
            raise ValidationError(_("La recomendación ya cambió de estado o fue archivada."))

    def _sign_nursery_step(self, step, state):
        return super().write({"state": state, "step_nursery_%s_by" % step: self.env.uid,
                              "step_nursery_%s_at" % step: fields.Datetime.now()})

    def action_nursery_issue(self):
        self._check_nursery_step({"status1"})
        self._check_nursery_advisory_scope()
        if (not self.date or not self.fecha_a_ejecutar or self.fecha_a_ejecutar < self.date
                or not self.nombre_asesor_id or not (self.descripcin or "").strip()
                or (is_html_empty(self.instructions_html) and not self.line_ids and not self.step_nursery_document)):
            raise ValidationError(_("Indique asesor, fechas, descripción y una instrucción, detalle o archivo."))
        worker, reviewer = self._nursery_public_staff()
        if (not worker.active or not reviewer.active or not worker.user_id.active or not reviewer.user_id.active
                or worker.user_id == reviewer.user_id):
            raise ValidationError(_("Asigne dos personas distintas con usuario activo para ejecutar y validar."))
        if (not worker.user_id.with_user(worker.user_id).has_group(_OPERATOR)
                or not reviewer.user_id.with_user(reviewer.user_id).has_group(_MANAGER)):
            raise ValidationError(_("Revise el acceso del responsable a Operación de vivero y de la jefatura a Administración de vivero."))
        return self._sign_nursery_step("issued", _ISSUED)

    def action_nursery_report(self):
        self._check_nursery_step({_ISSUED})
        if not self.step_nursery_can_report:
            raise AccessError(_("Solo el responsable asignado puede informar el resultado."))
        if not self.step_nursery_result or not (self.step_nursery_feedback or "").strip():
            raise ValidationError(_("Indique si se realizó y explique el resultado o el motivo pendiente."))
        return self._sign_nursery_step("reported", "status2" if self.step_nursery_result == "done" else _SKIPPED)

    def action_nursery_validate(self):
        self._check_nursery_step({"status2", _SKIPPED})
        if not self.step_nursery_can_validate:
            raise AccessError(_("Solo la jefatura asignada puede validar la respuesta."))
        if not (self.step_nursery_validation_note or "").strip():
            raise ValidationError(_("Registre un comentario de revisión."))
        return self._sign_nursery_step("validated", "status3" if self.state == "status2" else _VERIFIED_NO)

    def action_nursery_print(self):
        self.ensure_one()
        self.check_access("read")
        if (not self.env.user.has_group(_OPERATOR) or self.step_nursery_company_id != self.env.company
                or not self.step_nursery_issued_at):
            raise AccessError(_("Imprima una recomendación emitida de la empresa activa."))
        return self.env.ref("step_nursery_operations.action_report_nursery_advisory").report_action(self)

    @api.ondelete(at_uninstall=False)
    def _keep_nursery_advisory(self):
        self._lock_nursery_advisory()
        if self.filtered(lambda row: row.step_nursery_company_id and row.state != "status1"):
            raise ValidationError(_("Conserve las recomendaciones emitidas y sus respaldos."))


class NurseryAdvisoryLine(models.Model):
    _inherit = "step.agriculture.advisory.line"

    @api.model
    def _check_nursery_detail(self, documents):
        documents._lock_nursery_advisory()
        if any(doc.step_nursery_company_id and doc.state != "status1" for doc in documents):
            raise ValidationError(_("Las instrucciones emitidas conservan los detalles originales."))

    @api.model_create_multi
    def create(self, vals_list):
        ids = {vals.get("advisory_id", self.env.context.get("default_advisory_id")) for vals in vals_list}
        self._check_nursery_detail(self.env["step.agriculture.advisory"].browse(sorted(ids - {None, False})))
        return super().create(vals_list)

    def write(self, vals):
        self._check_nursery_detail(self.advisory_id)
        if "advisory_id" in vals:
            target = self.env["step.agriculture.advisory"].browse(vals["advisory_id"])
            if any(line.advisory_id != target and (target.step_nursery_company_id
                    or line.advisory_id.step_nursery_company_id) for line in self):
                raise ValidationError(_("No traslade una instrucción entre recomendaciones de vivero."))
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _check_nursery_detail_removal(self):
        self._check_nursery_detail(self.advisory_id)


class NurseryAdvisoryWorkorder(models.Model):
    _inherit = "mrp.workorder"

    def action_nursery_advisories(self):
        self.ensure_one()
        self.check_access("read")
        if (not self.env.user.has_group(_OPERATOR) or self.company_id != self.env.company
                or not self.step_is_nursery_manufacturing):
            raise AccessError(_("Seleccione una orden de trabajo del vivero de la empresa activa."))
        action = self.env["ir.actions.actions"]._for_xml_id("step_nursery_operations.action_nursery_advisory")
        action.update({
            "domain": [("step_nursery_company_id", "=", self.company_id.id), ("step_nursery_workorder_id", "=", self.id)],
            "context": {"default_step_nursery_company_id": self.company_id.id, "default_step_nursery_workorder_id": self.id},
        })
        return action
