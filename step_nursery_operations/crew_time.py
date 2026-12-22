from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError


_CREW_ENTRY = object()


class NurseryCrewWorkorder(models.Model):
    _inherit = "mrp.workorder"

    def _check_nursery_crew_time(self):
        self.ensure_one()
        if not self.env.user.has_group("step_nursery_operations.group_nursery_operator"):
            raise AccessError(_("El registro de cuadrillas requiere permisos de Operación de vivero."))
        self.check_access("write")
        self.production_id.check_access("write")
        if self.company_id != self.env.company or self.production_id.company_id != self.env.company:
            raise AccessError(_("Seleccione una OT de la empresa activa."))
        if (not self.step_is_nursery_manufacturing or self.state in ("done", "cancel")
                or self.production_id.state not in ("confirmed", "progress", "to_close")):
            raise UserError(_("Seleccione una OT abierta de una fabricación de vivero confirmada."))
        self._check_nursery_approval()

    def action_nursery_crew_time(self):
        self._check_nursery_crew_time()
        action = self.env["ir.actions.actions"]._for_xml_id("step_nursery_operations.action_nursery_crew_time")
        action["context"] = {"default_workorder_id": self.id}
        return action


class NurseryCrewProductivity(models.Model):
    _inherit = "mrp.workcenter.productivity"

    step_nursery_crew_id = fields.Many2one(
        "hr.salary.custom", string="Cuadrilla", check_company=True, copy=False,
        readonly=True, ondelete="restrict", groups="step_nursery_operations.group_nursery_operator",
    )

    @api.constrains("step_nursery_crew_id")
    def _check_nursery_crew_origin(self):
        if self.env.context.get("nursery_crew_entry") is not _CREW_ENTRY and self.filtered("step_nursery_crew_id"):
            raise AccessError(_("Registre la cuadrilla desde la acción de horas de la OT."))


class NurseryCrewTime(models.TransientModel):
    _name = "step.nursery.crew.time"
    _description = "Registro de horas por cuadrilla"
    _check_company_auto = True

    company_id = fields.Many2one("res.company", required=True, readonly=True, default=lambda self: self.env.company)
    workorder_id = fields.Many2one("mrp.workorder", string="Orden de trabajo", required=True, check_company=True)
    crew_id = fields.Many2one("hr.salary.custom", string="Cuadrilla", check_company=True)
    # Filtering the relation on hr.employee.active prefetches private HR columns.
    # Check activity explicitly in the public directory, including on submission.
    available_employee_ids = fields.Many2many(
        "hr.employee", compute="_compute_available_employees", context={"active_test": False},
    )
    employee_ids = fields.Many2many(
        "hr.employee", "step_nursery_crew_selection_rel", "wizard_id", "employee_id",
        string="Participantes", required=True, check_company=True, context={"active_test": False},
    )
    date_start = fields.Datetime(string="Inicio", required=True)
    date_end = fields.Datetime(string="Término", required=True, default=fields.Datetime.now)
    shift = fields.Integer(string="Turno", required=True, default=1)
    employee_count = fields.Integer(string="Personas", compute="_compute_hours")
    hours = fields.Float(string="Horas por persona", compute="_compute_hours")
    total_hours = fields.Float(string="Horas de la cuadrilla", compute="_compute_hours")

    def _eligible_employees(self):
        self.ensure_one()
        order = self.workorder_id
        if not order:
            return self.env["hr.employee"]
        order.check_access("read")
        if self.company_id != self.env.company or order.company_id != self.env.company:
            raise AccessError(_("La orden debe pertenecer a la empresa activa."))
        assigned = order.with_context(active_test=False, prefetch_fields=False).employee_assigned_ids
        crew = self.crew_id
        if crew:
            crew.check_access("read")
            if (crew.company_id != self.env.company or crew.state != "progress"
                    or crew.group_type not in ("propio", "contratista")):
                raise ValidationError(_("Seleccione una cuadrilla en progreso de la empresa activa."))
            lines = crew.salary_line if crew.group_type == "propio" else crew.contract_line
            lines.check_access("read")
            assigned = lines.employee_id & assigned if assigned else lines.employee_id
        # Use the same public personnel directory as the mobile OT. Never read private employee fields.
        # Its SQL view reads hr_employee. Make changes in this transaction
        # visible before checking whether each participant is still active.
        assigned.flush_recordset(["active", "company_id"])
        visible = self.env["hr.employee.public"].search([
            ("id", "in", assigned.ids), ("company_id", "=", self.env.company.id), ("active", "=", True),
        ])
        return self.env["hr.employee"].browse(visible.ids)

    @api.depends("workorder_id.employee_assigned_ids", "company_id", "crew_id.state", "crew_id.group_type",
                 "crew_id.salary_line.employee_id", "crew_id.contract_line.employee_id")
    def _compute_available_employees(self):
        for wizard in self:
            wizard.available_employee_ids = wizard._eligible_employees()

    @api.onchange("workorder_id", "crew_id")
    def _onchange_participants(self):
        self.employee_ids = self.available_employee_ids

    @api.onchange("crew_id")
    def _onchange_crew_schedule(self):
        if not self.crew_id or self.crew_id.company_id != self.env.company:
            return
        if self.crew_id.date_init:
            self.date_start = self.crew_id.date_init
        if self.crew_id.date_to:
            self.date_end = self.crew_id.date_to

    @api.depends("date_start", "date_end", "employee_ids")
    def _compute_hours(self):
        for wizard in self:
            duration = wizard.date_end - wizard.date_start if wizard.date_start and wizard.date_end else timedelta()
            wizard.employee_count = len(wizard.employee_ids)
            wizard.hours = max(0, duration.total_seconds()) / 3600
            wizard.total_hours = wizard.hours * wizard.employee_count

    def _check_submission(self):
        self.workorder_id._check_nursery_crew_time()
        if not self.employee_ids or self.employee_ids - self._eligible_employees():
            raise ValidationError(_("Revise los participantes autorizados para esta OT y cuadrilla."))
        if (not self.date_start or not self.date_end
                or not timedelta() < self.date_end - self.date_start <= timedelta(days=1)):
            raise ValidationError(_("El término debe ser posterior al inicio y el intervalo no puede superar 24 horas."))
        if not 1 <= self.shift <= (self.workorder_id.step_nursery_shift_count or 999):
            raise ValidationError(_("Revise el número de turno configurado en la OT."))
        if ((self.crew_id.date_init and self.date_start < self.crew_id.date_init)
                or (self.crew_id.date_to and self.date_end > self.crew_id.date_to)):
            raise ValidationError(_("El intervalo debe estar dentro del horario de la cuadrilla."))

    def _check_overlaps(self):
        # Serialize crew submissions for the same person even across different work orders.
        self.env.cr.execute(
            "SELECT bool_and(pg_try_advisory_xact_lock(hashtext(%s), id)) FROM unnest(%s::int[]) AS people(id)",
            (self._name, sorted(self.employee_ids.ids)),
        )
        if not self.env.cr.fetchone()[0]:
            raise UserError(_("Hay otro registro de horas en curso para este personal. Vuelva a revisar el intervalo."))
        if self.env["mrp.workcenter.productivity"].search_count([
            ("company_id", "=", self.env.company.id), ("employee_id", "in", self.employee_ids.ids),
            ("date_start", "<", self.date_end), "|", ("date_end", "=", False), ("date_end", ">", self.date_start),
        ], limit=1):
            raise ValidationError(_("Hay participantes con tiempo abierto o ya registrado en ese intervalo. Revise las OT."))

    def action_register(self):
        self.ensure_one()
        self.check_access("write")
        self._check_submission()
        self._check_overlaps()
        order = self.workorder_id
        production = order.production_id
        self.env.cr.execute("SELECT id FROM mrp_production WHERE id = %s FOR UPDATE", (production.id,))
        self.env.cr.execute("SELECT id FROM mrp_workorder WHERE id = %s FOR UPDATE", (order.id,))
        if self.crew_id:
            self.env.cr.execute("SELECT id FROM hr_salary_custom WHERE id = %s FOR SHARE", (self.crew_id.id,))
            self.crew_id.invalidate_recordset()
        production.invalidate_recordset()
        order.invalidate_recordset()
        self._check_submission()
        loss = self.env["mrp.workcenter.productivity.loss"].search([("loss_type", "=", "productive")], limit=1)
        if not loss:
            raise UserError(_("Configure un motivo de tiempo productivo antes de registrar las horas."))
        times = self.env["mrp.workcenter.productivity"].with_context(nursery_crew_entry=_CREW_ENTRY).create([{
            "workorder_id": order.id, "workcenter_id": order.workcenter_id.id,
            "employee_id": employee.id, "user_id": self.env.uid, "loss_id": loss.id,
            "date_start": self.date_start, "date_end": self.date_end, "step_nursery_shift_number": self.shift,
            "step_nursery_crew_id": self.crew_id.id,
        } for employee in self.employee_ids])
        pending = times.filtered(lambda row: not row.step_nursery_contract_found or not row.step_nursery_contract_rate)
        message = _("Se registraron horas para %(count)s personas.", count=len(times))
        if pending:
            message += " " + _("Quedan %(count)s tarifas de contrato por revisar.", count=len(pending))
        return {
            "type": "ir.actions.client", "tag": "display_notification",
            "params": {"title": _("Horas por cuadrilla"), "message": message,
                       "type": "warning" if pending else "success", "sticky": bool(pending),
                       "next": {"type": "ir.actions.act_window_close"}},
        }
