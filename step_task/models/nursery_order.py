from odoo import _, api, fields, models
from odoo.exceptions import ValidationError


class StepTarja(models.Model):
    _inherit = "step.tarja"

    task_nursery_enabled = fields.Boolean(compute="_compute_task_nursery_settings")
    task_parent_domain = fields.Binary(compute="_compute_task_nursery_settings")
    task_order_scope = fields.Selection([("detailed", "OT Detallada"), ("general", "OT General")],
                                        string="Alcance de OT")
    task_parent_cost_id = fields.Many2one("account.analytic.account", string="Centro de costos padre",
                                          ondelete="restrict")
    task_production_id = fields.Many2one("mrp.production", string="Orden de fabricación", ondelete="restrict")
    task_workorder_id = fields.Many2one("mrp.workorder", string="OT de Viveros", ondelete="restrict")

    @api.model
    def _task_nursery_for(self, company):
        return bool(getattr(company, "step_nursery_company", False)
                    and "step_cost_pool" in self.env["account.analytic.account"]._fields)

    @api.depends("company_id")
    def _compute_task_nursery_settings(self):
        for order in self:
            order.task_nursery_enabled = order._task_nursery_for(order.company_id)
            order.task_parent_domain = (
                [("company_id", "=", order.company_id.id), ("step_cost_pool", "=", True)]
                if order.task_nursery_enabled else [("id", "=", False)]
            )

    @api.onchange("task_order_scope")
    def _onchange_task_order_scope(self):
        if self.task_order_scope == "general":
            self.task_production_id = False
            self.task_workorder_id = False
        else:
            self.task_parent_cost_id = False

    @api.onchange("task_production_id")
    def _onchange_task_production(self):
        if self.task_workorder_id.production_id != self.task_production_id:
            self.task_workorder_id = False

    @api.constrains("company_id", "task_order_scope", "task_parent_cost_id", "task_production_id", "task_workorder_id")
    def _check_task_nursery_scope(self):
        for order in self:
            scope, center = order.task_order_scope, order.task_parent_cost_id
            production, workorder = order.task_production_id, order.task_workorder_id
            if (scope or center or production or workorder) and not order._task_nursery_for(order.company_id):
                raise ValidationError(_("La modalidad de vivero no está disponible para esta empresa."))
            if scope == "general":
                if not center or not center.step_cost_pool or center.company_id != order.company_id:
                    raise ValidationError(_("Seleccione un centro de costos padre de esta empresa."))
                if production or workorder:
                    raise ValidationError(_("Una OT General no admite vínculos a fabricación."))
                if order.tarja_registry.cost_id:
                    raise ValidationError(_("Quite los centros del detalle antes de convertir la orden a General."))
            elif center or ((production or workorder) and scope != "detailed"):
                raise ValidationError(_("Seleccione el alcance correspondiente a los datos de la orden."))
            if production and production.company_id != order.company_id:
                raise ValidationError(_("La orden de fabricación debe pertenecer a esta empresa."))
            if workorder and workorder.production_id != production:
                raise ValidationError(_("La OT de Viveros debe pertenecer a la orden de fabricación seleccionada."))

    def _task_apply_parent_to_costing(self):
        for order in self.filtered(lambda item: item.task_order_scope == "general"):
            order._check_task_nursery_scope()
            order.tarja_line.write({"cost_id": order.task_parent_cost_id.id})
            order.tarja_cost_line.write({"cost_id": order.task_parent_cost_id.id})

    def _task_transmit_nursery(self):
        self.ensure_one()
        self._check_task_nursery_scope()
        if self.mobile_status != "reviewed":
            raise ValidationError(_("Revise la orden antes de transmitirla a Actividades."))
        if self.tarja_line or self.tarja_cost_line:
            raise ValidationError(_("Esta orden ya tiene líneas de costeo. Revise Actividades antes de transmitir."))
        own = self.tarja_type == "propio"
        model = self.env["step.tarja.line" if own else "step.tarja.cost.line"]
        grouped = {}
        for line in self.tarja_registry:
            center = self.task_parent_cost_id if self.task_order_scope == "general" else line.cost_id
            if not (line.employee_id and line.labor_id and center):
                raise ValidationError(_("Cada registro requiere trabajador, labor y centro de costos efectivo."))
            key = (line.employee_id.id, center.id, line.labor_id.id, line.uom_id.id, line.contract_id.id)
            if key not in grouped:
                values = {
                    "tarja_id" if own else "tarja_cost_id": self.id,
                    "employee_id": line.employee_id.id, "cost_id": center.id,
                    "labor_id": line.labor_id.id, "uom_id": line.uom_id.id,
                    "quantity": 0.0, "hrs": 0.0,
                }
                if own:
                    values.update(contract_id=line.contract_id.id, hrs_extra=0.0)
                grouped[key] = values
            values = grouped[key]
            values["quantity"] += line.quantity
            values["hrs"] += line.hrs if own else line.hrs + line.hrs_extra
            if own:
                values["hrs_extra"] += line.hrs_extra
        model.create(list(grouped.values()))
        self.write({"mobile_status": "sent", "send_type": "total" if self.hora_cierre else "parcial"})

    def action_costeo(self):
        self._task_apply_parent_to_costing()
        return super().action_costeo()

    def action_conta(self):
        self._task_apply_parent_to_costing()
        return super().action_conta()


class StepTarjaRegistry(models.Model):
    _inherit = "step.tarja.registry"

    @api.constrains("cost_id", "tarja_id")
    def _check_task_general_cost(self):
        for line in self.filtered("cost_id"):
            scope, center = line.tarja_id.task_order_scope, line.cost_id
            if scope == "general":
                raise ValidationError(_("El centro de una OT General se registra solo en el encabezado."))
            if scope == "detailed" and (
                center.step_cost_pool or center.company_id and center.company_id != line.tarja_id.company_id
            ):
                raise ValidationError(_("La OT Detallada requiere un centro de trabajo de la compañía."))
