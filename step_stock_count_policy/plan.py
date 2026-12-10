from odoo import _, api, Command, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tools import float_is_zero


class CountPlan(models.Model):
    _name = "step.stock.count.plan"
    _description = "Toma programada de inventario"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "scheduled_date, id"
    _check_company_auto = True

    name = fields.Char(string="Conteo", required=True)
    company_id = fields.Many2one("res.company", string="Compañía", required=True, index=True,
                                default=lambda self: self.env.company)
    product_id = fields.Many2one("product.product", string="Producto", required=True, check_company=True, index=True)
    location_id = fields.Many2one("stock.location", string="Ubicación exacta", required=True,
                                 check_company=True, index=True)
    scheduled_date = fields.Date(string="Fecha programada", required=True, index=True)
    validation_date = fields.Date(string="Fecha de validación", readonly=True, copy=False)
    validator_id = fields.Many2one("res.users", string="Validado por", readonly=True, copy=False)
    user_ids = fields.Many2many("res.users", string="Equipo de conteo", required=True)
    assignment_ids = fields.One2many("step.stock.count.assignment", "plan_id", string="Cumplimiento por persona")
    move_ids = fields.One2many("stock.move", "step_count_plan_id", string="Ajustes de inventario")

    _sql_constraints = [
        ("stock_count_date_unique", "UNIQUE(company_id, product_id, location_id, scheduled_date)",
         "Ya existe un conteo para ese producto, ubicación y fecha."),
    ]

    @api.constrains("company_id", "location_id", "product_id", "user_ids")
    def _check_count_scope(self):
        stock_group = self.env.ref("stock.group_stock_user")
        for plan in self:
            if (plan.location_id.usage != "internal" or plan.location_id.company_id != plan.company_id
                    or not plan.product_id.is_storable):
                raise ValidationError(_("Seleccione un producto almacenable y una ubicación interna de la compañía."))
            if not plan.user_ids or any(not user.active or user.share or plan.company_id not in user.company_ids
                                        or stock_group not in user.groups_id for user in plan.user_ids.sudo()):
                raise ValidationError(_("El equipo debe tener acceso interno a Inventario en la compañía."))

    @api.model_create_multi
    def create(self, vals_list):
        if any({"validation_date", "validator_id", "assignment_ids", "move_ids"} & vals.keys() for vals in vals_list):
            raise AccessError(_("El cumplimiento se registra a partir del inventario físico."))
        plans = super().create(vals_list)
        plans._create_assignments()
        return plans

    def write(self, vals):
        if {"company_id", "location_id", "product_id", "scheduled_date", "user_ids",
                "validation_date", "validator_id", "assignment_ids", "move_ids"} & vals.keys():
            raise UserError(_("El producto, la ubicación, la fecha y el equipo se fijan al programar el conteo."))
        return super().write(vals)

    def _create_assignments(self):
        assignments = self.env["step.stock.count.assignment"].sudo()
        event_model = self.env["calendar.event"].sudo().with_context(
            no_mail_to_attendees=True, dont_notify=True, mail_create_nosubscribe=True, tracking_disable=True,
        )
        activity_model = self.env["mail.activity"].sudo().with_context(mail_activity_quick_update=True)
        activity_type = self.env.ref("mail.mail_activity_data_todo")
        for plan in self:
            for user in plan.user_ids:
                activity = activity_model.create({
                    "res_model_id": self.env["ir.model"]._get_id(self._name),
                    "res_id": plan.id, "activity_type_id": activity_type.id,
                    "date_deadline": plan.scheduled_date, "summary": plan.name, "user_id": user.id,
                })
                event = event_model.create({
                    "name": plan.name, "user_id": user.id, "allday": True,
                    "start_date": plan.scheduled_date, "stop_date": plan.scheduled_date,
                    "start": fields.Datetime.to_datetime(plan.scheduled_date),
                    "stop": fields.Datetime.to_datetime(plan.scheduled_date),
                    "privacy": "private", "partner_ids": [Command.set(user.partner_id.ids)],
                    "activity_ids": [Command.link(activity.id)],
                    "res_model_id": self.env["ir.model"]._get_id(self._name), "res_id": plan.id,
                })
                assignments.create({"plan_id": plan.id, "user_id": user.id, "activity_id": activity.id,
                                    "event_id": event.id})

    def _lock_for_count(self):
        self.ensure_one()
        self.check_access("read")
        if not self.env.user.has_group("stock.group_stock_manager") and self.env.user not in self.user_ids:
            raise AccessError(_("Solo el equipo asignado puede registrar este conteo."))
        self.env.cr.execute("SELECT id FROM step_stock_count_plan WHERE id = %s FOR UPDATE", (self.id,))
        self.invalidate_recordset(["validation_date"])
        if self.validation_date:
            raise UserError(_("El conteo ya fue validado."))

    def _quant_domain(self):
        self.ensure_one()
        return [("product_id", "=", self.product_id.id), ("location_id", "=", self.location_id.id),
                ("company_id", "=", self.company_id.id)]

    def action_open_quants(self):
        self.ensure_one()
        self.check_access("read")
        action = self.env["stock.quant"].action_view_inventory()
        action.update(domain=self._quant_domain(), context=dict(
            action["context"], search_default_my_count=False, inventory_mode=True,
            default_product_id=self.product_id.id, default_location_id=self.location_id.id,
            step_count_plan=self.id,
        ))
        return action

    def _expected_quants(self):
        quants = self.env["stock.quant"].search(self._quant_domain())
        return quants.filtered(lambda quant: quant.inventory_quantity_set or not float_is_zero(
            quant.quantity, precision_rounding=quant.product_uom_id.rounding))

    def _check_full_inventory(self, counted):
        self.check_access("write")
        self._lock_for_count()
        required = self._expected_quants()
        if counted != required:
            raise UserError(_("Valide todas las cantidades desde la ficha del conteo programado."))
        if not required or any(quant.step_count_plan_id != self or not quant.inventory_quantity_set
                               for quant in required):
            raise UserError(_("Registre el conteo para cada lote, paquete y propietario de la ubicación."))
        if required.filtered("is_outdated"):
            raise UserError(_("Hubo movimientos posteriores al conteo. Registre nuevamente las cantidades."))
    def action_validate(self):
        self.ensure_one()
        if not self.env.user.has_group("stock.group_stock_manager"):
            raise AccessError(_("Solo un responsable de Inventario puede validar el conteo."))
        quants = self._expected_quants()
        self._check_full_inventory(quants)
        return quants.with_context(inventory_mode=True, step_count_plan=self.id).action_apply_inventory()

    def _record_validation(self):
        scoped = self.with_context(tz=self.company_id.partner_id.tz or "America/Santiago")
        actual_date = fields.Date.context_today(scoped)
        super().write({"validation_date": actual_date, "validator_id": self.env.user.id})
        self.assignment_ids.sudo().activity_id.action_archive()
        quants = self.env["stock.quant"].search([("step_count_plan_id", "=", self.id)])
        quants._set_count_capture(False)


class CountAssignment(models.Model):
    _name = "step.stock.count.assignment"
    _description = "Cumplimiento de toma de inventario por persona"
    _rec_name = "plan_id"
    _check_company_auto = True

    plan_id = fields.Many2one("step.stock.count.plan", string="Conteo", required=True, ondelete="cascade", index=True)
    company_id = fields.Many2one(related="plan_id.company_id", store=True, index=True)
    user_id = fields.Many2one("res.users", string="Persona", required=True, index=True)
    activity_id = fields.Many2one("mail.activity", string="Actividad", ondelete="set null")
    event_id = fields.Many2one("calendar.event", string="Calendario", ondelete="set null")
    scheduled_date = fields.Date(related="plan_id.scheduled_date", store=True, index=True)
    validation_date = fields.Date(related="plan_id.validation_date", store=True)
    completed = fields.Integer(string="Validadas", compute="_compute_progress", store=True)
    on_time = fields.Integer(string="En plazo", compute="_compute_progress", store=True)
    punctuality = fields.Float(string="% en plazo", compute="_compute_progress", store=True, aggregator="avg")
    status = fields.Selection([("waiting", "Pendiente"), ("overdue", "Vencida"),
                               ("on_time", "En plazo"), ("late", "Fuera de plazo")],
                              string="Cumplimiento", compute="_compute_status")

    _sql_constraints = [
        ("team_user_unique", "UNIQUE(plan_id, user_id)", "La persona ya forma parte del equipo de conteo."),
    ]

    @api.depends("scheduled_date", "validation_date")
    def _compute_progress(self):
        for line in self:
            line.completed = int(bool(line.validation_date))
            line.on_time = int(bool(line.validation_date and line.validation_date <= line.scheduled_date))
            line.punctuality = 100 * line.on_time

    @api.depends("scheduled_date", "validation_date", "on_time")
    def _compute_status(self):
        today = fields.Date.context_today(self)
        for line in self:
            if line.validation_date:
                line.status = "on_time" if line.on_time else "late"
            else:
                line.status = "overdue" if line.scheduled_date < today else "waiting"


class CountPlanner(models.TransientModel):
    _name = "step.stock.count.planner"
    _description = "Programar tomas según política"
    _check_company_auto = True

    company_id = fields.Many2one("res.company", string="Compañía", required=True,
                                default=lambda self: self.env.company)
    product_id = fields.Many2one("product.product", string="Producto", required=True, check_company=True)
    location_id = fields.Many2one("stock.location", string="Ubicación exacta", required=True, check_company=True)
    beginning = fields.Date(string="Desde", required=True, default=fields.Date.context_today)
    ending = fields.Date(string="Hasta", required=True)
    user_ids = fields.Many2many("res.users", string="Equipo de conteo", required=True)

    def action_schedule(self):
        self.ensure_one()
        self.check_access("read")
        if not self.env.user.has_group("stock.group_stock_manager"):
            raise AccessError(_("Solo un responsable de Inventario puede programar el conteo."))
        if not 0 <= (self.ending - self.beginning).days <= 366:
            raise UserError(_("Indique un período válido de hasta un año."))
        policy = self.product_id.product_tmpl_id._step_count_effective_policy()
        dates = policy._step_count_dates(self.beginning, self.ending)
        if not dates:
            raise UserError(_("La política de inventario no tiene fechas en el período seleccionado."))
        plan_model = self.env["step.stock.count.plan"]
        scope = {"company_id": self.company_id.id, "product_id": self.product_id.id,
                 "location_id": self.location_id.id}
        domain = [(key, "=", value) for key, value in scope.items()]
        existing = plan_model.search(domain + [("scheduled_date", "in", dates)])
        missing = sorted(set(dates) - set(existing.mapped("scheduled_date")))
        name = _("Conteo de %(product)s en %(location)s",
                 product=self.product_id.display_name, location=self.location_id.display_name)
        plans = existing | plan_model.create([
            dict(scope, scheduled_date=day, user_ids=[Command.set(self.user_ids.ids)], name=name)
            for day in missing
        ])
        action = self.env["ir.actions.act_window"]._for_xml_id("step_stock_count_policy.action_count_plan")
        action.update(domain=[("id", "in", plans.ids)])
        return action
