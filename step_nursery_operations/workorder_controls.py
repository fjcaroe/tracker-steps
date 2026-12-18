from markupsafe import Markup

from odoo import _, Command, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError


_APPROVAL = object()


class NurseryOperationApproval(models.Model):
    _inherit = "mrp.routing.workcenter"

    step_nursery_requires_approval = fields.Boolean(string="Requiere autorización antes de ejecutar")


class NurseryCycleDependencies(models.Model):
    _inherit = "step.nursery.cycle"

    def action_nursery_sequence_recipe(self):
        self.ensure_one()
        self.check_access("write")
        if not self.env.user.has_group("step_nursery_operations.group_nursery_manager"):
            raise AccessError(_("Solo un administrador de vivero puede configurar dependencias de la receta."))
        operations = self.operation_ids.sorted(lambda operation: (operation.sequence, operation.id))
        if len(operations) < 2 or len(operations.bom_id) != 1:
            raise UserError(_("Seleccione al menos dos etapas de una única receta."))
        operations.bom_id.write({"allow_operation_dependencies": True})
        for previous, operation in zip(operations, operations[1:]):
            if previous not in operation.blocked_by_operation_ids:
                operation.write({"blocked_by_operation_ids": [Command.link(previous.id)]})
        return True


class NurseryWorkorderControl(models.Model):
    _inherit = "mrp.workorder"

    step_nursery_requires_approval = fields.Boolean(related="operation_id.step_nursery_requires_approval")
    step_nursery_approved_by = fields.Many2one("res.users", string="Autorizada por", readonly=True, copy=False)
    step_nursery_approved_at = fields.Datetime(string="Fecha de autorización", readonly=True, copy=False)

    def action_nursery_approve(self):
        if not self.env.user.has_group("step_nursery_operations.group_nursery_manager"):
            raise AccessError(_("La autorización requiere un administrador de vivero."))
        self.check_access("write")
        for workorder in self:
            if not workorder.step_is_nursery_manufacturing or workorder.state in ("done", "cancel"):
                raise UserError(_("Autorice una orden de trabajo de vivero pendiente."))
        pending = self.filtered(lambda order: not order.step_nursery_approved_by)
        if pending:
            pending.with_context(nursery_approval=_APPROVAL).write({
                "step_nursery_approved_by": self.env.uid, "step_nursery_approved_at": fields.Datetime.now(),
            })
        return True

    def _check_nursery_approval(self):
        if self.filtered(lambda order: order.step_is_nursery_manufacturing and order.allow_workorder_dependencies
                         and order.blocked_by_workorder_ids.filtered(lambda previous: previous.state not in ("done", "cancel"))):
            raise UserError(_("Complete las etapas anteriores de la fabricación antes de ejecutar esta orden."))
        if self.filtered(lambda order: order.step_is_nursery_manufacturing and order.step_nursery_requires_approval
                         and not order.step_nursery_approved_by):
            raise UserError(_("Esta etapa requiere autorización de un administrador de vivero antes de ejecutarla."))

    def button_start(self, *args, **kwargs):
        self._check_nursery_approval()
        return super().button_start(*args, **kwargs)

    def button_finish(self, *args, **kwargs):
        self._check_nursery_approval()
        return super().button_finish(*args, **kwargs)

    def _notify_nursery_assignments(self, previous):
        for order in self.filtered("step_is_nursery_manufacturing"):
            new = order.employee_assigned_ids - previous.get(order.id, self.env["hr.employee"])
            users = new.sudo().user_id.filtered(lambda user: user.active and order.company_id in user.company_ids)
            if not users:
                continue
            subject = _("Nueva orden de trabajo de vivero")
            message = _("Se te asignó %(workorder)s, fabricación %(production)s.",
                        workorder=order.name, production=order.production_id.name)
            url = "/odoo/mrp.production/%s" % order.production_id.id
            order.production_id.with_context(mail_notify_force_send=False).message_post(
                body=Markup('<p>{}</p><p><a href="{}">{}</a></p>').format(message, url, _("Abrir fabricación")),
                message_type="notification", subtype_xmlid="mail.mt_note", partner_ids=users.partner_id.ids)
            for user in users:
                self.env["bus.bus"]._sendone(user.partner_id, "simple_notification", {
                    "title": subject, "message": message, "type": "info", "sticky": True,
                })

    @api.model_create_multi
    def create(self, vals_list):
        if self.env.context.get("nursery_approval") is not _APPROVAL and any(
                {"step_nursery_approved_by", "step_nursery_approved_at"} & vals.keys() for vals in vals_list):
            raise AccessError(_("Use la acción de autorización de órdenes."))
        result = super().create(vals_list)
        result.filtered("employee_assigned_ids")._notify_nursery_assignments({})
        return result

    def write(self, vals):
        if {"step_nursery_approved_by", "step_nursery_approved_at"} & vals.keys() and self.env.context.get("nursery_approval") is not _APPROVAL:
            raise AccessError(_("Use la acción de autorización de órdenes."))
        if vals.get("state") in ("progress", "done"):
            self._check_nursery_approval()
        assignments = "employee_assigned_ids" in vals
        previous = {order.id: order.employee_assigned_ids for order in self} if assignments else {}
        result = super().write(vals)
        if assignments:
            self._notify_nursery_assignments(previous)
        return result

    def _nursery_total_seeds_used(self):
        self.ensure_one()
        recorded = self.time_ids.filtered(lambda line: line.step_nursery_tray_qty > 0 and line.date_end)
        return sum(recorded.mapped("step_nursery_daily_seeds_used")) if recorded and all(recorded.mapped("step_nursery_daily_seeds_used")) else self.step_nursery_seeds_used


class NurseryDailySowing(models.Model):
    _inherit = "mrp.workcenter.productivity"

    step_nursery_daily_seeds_used = fields.Integer(string="Semillas utilizadas en la jornada")

    @api.constrains("step_nursery_daily_seeds_used")
    def _check_daily_seeds(self):
        if any(line.step_nursery_daily_seeds_used < 0 for line in self):
            raise ValidationError(_("Registre un número no negativo de semillas utilizadas."))
