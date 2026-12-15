from math import isfinite

from odoo import _, api, Command, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError


MANAGER = "maintenance.group_equipment_manager"
BILLING = "account.group_account_invoice"


class MaintenanceRequest(models.Model):
    _inherit = "maintenance.request"

    step_cost_currency_id = fields.Many2one(related="company_id.currency_id", groups=MANAGER)
    step_labor_ids = fields.One2many(
        "step.maintenance.labor", "request_id", string="Operarios", groups=MANAGER,
    )
    step_expense_ids = fields.One2many(
        "step.maintenance.expense", "request_id", string="Otros gastos", groups=MANAGER,
    )
    step_extra_cost = fields.Monetary(
        string="Total operarios y otros gastos", currency_field="step_cost_currency_id",
        compute="_compute_step_extra_cost", groups=MANAGER,
    )

    @api.depends("step_labor_ids.amount", "step_expense_ids.amount")
    def _compute_step_extra_cost(self):
        for request in self:
            request.step_extra_cost = sum(request.step_labor_ids.mapped("amount")) + sum(
                request.step_expense_ids.mapped("amount")
            )

    def write(self, vals):
        if "company_id" in vals:
            self.check_access("write")
            for request in self.sudo():
                if request.company_id.id != vals["company_id"] and (request.step_labor_ids or request.step_expense_ids):
                    raise ValidationError(_("No puede cambiar la compañía de una OT con costos registrados."))
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_except_with_bills(self):
        self.check_access("unlink")
        if self.sudo().step_expense_ids.filtered("bill_id"):
            raise UserError(_("No puede eliminar una OT con facturas de proveedor vinculadas."))


class MaintenanceLabor(models.Model):
    _name = "step.maintenance.labor"
    _description = "Horas de operario en una OT de mantenimiento"
    _order = "date, id"
    _check_company_auto = True

    request_id = fields.Many2one("maintenance.request", required=True, ondelete="cascade", index=True)
    company_id = fields.Many2one(related="request_id.company_id", store=True, index=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    employee_id = fields.Many2one("hr.employee", string="Trabajador", required=True, check_company=True)
    date = fields.Date(string="Fecha", required=True, default=fields.Date.context_today)
    task_id = fields.Many2one(
        "product.product", string="Tarea", required=True, check_company=True, domain=[("is_labor", "=", True)],
    )
    hours = fields.Float(string="Horas", required=True, digits=(16, 2))
    hourly_rate = fields.Float(string="Costo Hr", compute="_compute_hourly_rate", store=True, digits=(16, 6))
    amount = fields.Monetary(string="Costo total", compute="_compute_amount", store=True)

    @api.depends("employee_id", "date", "company_id")
    def _compute_hourly_rate(self):
        contracts = self.env["hr.contract"].sudo()
        for line in self:
            rate = 0.0
            if line.employee_id and line.date and line.company_id:
                matches = contracts.search([
                    ("employee_id", "=", line.employee_id.id), ("company_id", "=", line.company_id.id),
                    ("date_start", "<=", line.date),
                    "|", "&", ("state", "=", "open"), ("date_end", "=", False),
                    "&", ("state", "in", ("open", "close")), ("date_end", ">=", line.date),
                ], limit=2)
                if len(matches) == 1:
                    rate = matches.cost_hora
            line.hourly_rate = rate

    @api.depends("hourly_rate", "hours", "currency_id")
    def _compute_amount(self):
        for line in self:
            line.amount = line.currency_id.round(line.hours * line.hourly_rate) if line.currency_id else 0.0

    @api.constrains("employee_id", "date", "request_id", "task_id", "hours")
    def _check_labor_cost(self):
        for line in self:
            line.request_id.check_access("write")
            if not line.company_id or line.employee_id.company_id != line.company_id or not line.task_id.is_labor:
                raise ValidationError(_("Seleccione un trabajador de la compañía y una tarea del maestro de labores."))
            if not isfinite(line.hours) or line.hours <= 0:
                raise ValidationError(_("Ingrese una cantidad positiva de horas."))
            if not isfinite(line.hourly_rate) or line.hourly_rate <= 0:
                raise ValidationError(_("El trabajador debe tener un único contrato vigente con Costo Hora para la fecha indicada."))

    @api.model_create_multi
    def create(self, vals_list):
        if any("hourly_rate" in vals for vals in vals_list):
            raise AccessError(_("El Costo Hora se obtiene del contrato."))
        return super().create(vals_list)

    def write(self, vals):
        if {"request_id", "hourly_rate"} & vals.keys():
            raise AccessError(_("La OT y el costo horario no se pueden cambiar directamente."))
        return super().write(vals)


class MaintenanceExpense(models.Model):
    _name = "step.maintenance.expense"
    _description = "Otro gasto en una OT de mantenimiento"
    _order = "date, id"
    _check_company_auto = True

    request_id = fields.Many2one("maintenance.request", required=True, ondelete="cascade", index=True)
    company_id = fields.Many2one(related="request_id.company_id", store=True, index=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    partner_id = fields.Many2one("res.partner", string="Proveedor", check_company=True)
    date = fields.Date(string="Fecha", required=True, default=fields.Date.context_today)
    document_type = fields.Selection(
        [("other", "Otro gasto"), ("invoice", "Factura")], string="Documento", required=True, default="other",
    )
    reference = fields.Char(string="Folio factura")
    product_id = fields.Many2one(
        "product.product", string="Producto", check_company=True, domain=[("purchase_ok", "=", True)],
    )
    detail = fields.Char(string="Detalle")
    quantity = fields.Float(string="Cantidad", required=True, default=1, digits="Product Unit of Measure")
    price_unit = fields.Float(string="Unitario", required=True, digits="Product Price")
    amount = fields.Monetary(string="Total", compute="_compute_amount", store=True)
    bill_id = fields.Many2one(
        "account.move", string="Factura de proveedor", ondelete="set null", readonly=True,
        check_company=True, index=True, groups=BILLING,
    )
    has_bill = fields.Boolean(compute="_compute_has_bill", compute_sudo=True)

    @api.depends("bill_id")
    def _compute_has_bill(self):
        for line in self:
            line.has_bill = bool(line.bill_id)

    @api.depends("quantity", "price_unit", "currency_id")
    def _compute_amount(self):
        for line in self:
            line.amount = line.currency_id.round(line.quantity * line.price_unit) if line.currency_id else 0

    @api.constrains("request_id", "partner_id", "product_id", "document_type", "reference", "detail", "quantity", "price_unit")
    def _check_expense(self):
        for line in self:
            line.request_id.check_access("write")
            if not line.company_id or not (line.product_id or line.detail):
                raise ValidationError(_("Indique la compañía de la OT y un producto o detalle para el gasto."))
            if not isfinite(line.quantity) or not isfinite(line.price_unit) or line.quantity <= 0 or line.price_unit < 0:
                raise ValidationError(_("La cantidad debe ser positiva y el precio unitario no puede ser negativo."))
            if line.document_type == "invoice" and not (line.partner_id and line.reference and line.product_id):
                raise ValidationError(_("Indique proveedor, folio y producto para la factura."))

    @api.model_create_multi
    def create(self, vals_list):
        if any("bill_id" in vals for vals in vals_list):
            raise AccessError(_("Abra la factura desde el gasto de mantenimiento."))
        return super().create(vals_list)

    def write(self, vals):
        self.check_access("write")
        if {"request_id", "bill_id"} & vals.keys() or self.sudo().filtered("bill_id"):
            raise UserError(_("Los gastos vinculados a una factura se corrigen desde la factura."))
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_except_billed(self):
        if self.sudo().filtered("bill_id"):
            raise UserError(_("No puede eliminar un gasto vinculado a una factura."))

    def action_open_vendor_bill(self):
        self.ensure_one()
        self.check_access("write")
        self.request_id.check_access("write")
        if not self.env.user.has_group(BILLING):
            raise AccessError(_("Se requiere el permiso de facturación de proveedores."))
        if self.document_type != "invoice":
            raise UserError(_("Seleccione Factura en el tipo de documento."))

        partner = self.partner_id.commercial_partner_id
        reference = self.reference.strip()
        if not reference:
            raise ValidationError(_("Indique el folio de la factura."))
        key = f"{self.company_id.id}:{partner.id}:{reference.casefold()}"
        self.env.cr.execute("SELECT pg_advisory_xact_lock(hashtext(%s), hashtext(%s))", (self._name, key))
        self.invalidate_recordset(["bill_id"])
        bill = self.bill_id
        if not bill:
            bills = self.env["account.move"].with_company(self.company_id)
            previous = bills.search([
                ("company_id", "=", self.company_id.id), ("commercial_partner_id", "=", partner.id),
                ("move_type", "=", "in_invoice"), ("ref", "=", reference),
            ], limit=1)
            if previous:
                raise UserError(_("Ya existe una factura con ese proveedor y folio. Revísela en Facturas de proveedor."))
            expenses = self.search([
                ("request_id", "=", self.request_id.id), ("document_type", "=", "invoice"),
                ("partner_id", "=", self.partner_id.id), ("date", "=", self.date),
                ("reference", "=", self.reference), ("bill_id", "=", False),
            ])
            bill = bills.create({
                "move_type": "in_invoice", "company_id": self.company_id.id, "partner_id": self.partner_id.id,
                "invoice_date": self.date, "ref": reference, "invoice_origin": self.request_id.name,
                "currency_id": self.currency_id.id,
                "invoice_line_ids": [Command.create({
                    "product_id": line.product_id.id, "name": line.detail or line.product_id.display_name,
                    "quantity": line.quantity, "price_unit": line.price_unit,
                }) for line in expenses],
            })
            super(MaintenanceExpense, expenses).write({"bill_id": bill.id})
        bill.check_access("read")
        return {
            "type": "ir.actions.act_window", "name": _("Factura de proveedor"),
            "res_model": "account.move", "res_id": bill.id, "views": [(False, "form")], "target": "current",
        }
