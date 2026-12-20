from collections import defaultdict
from datetime import timedelta
from math import isfinite

from markupsafe import Markup

from odoo import _, Command, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tools import float_compare, formatLang


_PROGRAM_FLOW = object()


class NurserySalesProgram(models.Model):
    _name = "step.nursery.sales.program"
    _description = "Programa de ventas de vivero"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "date_start desc, series_code, version desc"
    _check_company_auto = True

    name = fields.Char(string="Nombre programa", required=True, tracking=True)
    series_code = fields.Char(string="Código", required=True, readonly=True, copy=False, default="Nuevo", index=True)
    version = fields.Integer(string="Versión", default=1, required=True, readonly=True, copy=False)
    previous_version_id = fields.Many2one("step.nursery.sales.program", string="Versión anterior", readonly=True, copy=False)
    state = fields.Selection([("created", "Creado"), ("validated", "Validado"), ("current", "Vigente"),
                              ("replaced", "Reemplazado")], default="created", required=True, readonly=True, copy=False, tracking=True)
    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company)
    warehouse_id = fields.Many2one("stock.warehouse", string="Bodega", required=True, check_company=True,
        default=lambda self: self.env["stock.warehouse"].search([("company_id", "=", self.env.company.id)], limit=1))
    season_id = fields.Many2one("step.temporada", string="Temporada", required=True, check_company=True, ondelete="restrict")
    species_id = fields.Many2one("step.especie", string="Especie", required=True, check_company=True, ondelete="restrict")
    date_start = fields.Date(string="Fecha entrega desde", required=True)
    date_end = fields.Date(string="Fecha entrega hasta", required=True)
    currency_id = fields.Many2one("res.currency", string="Moneda", required=True, default=lambda self: self.env.company.currency_id)
    program_type = fields.Selection([("general", "General"), ("maquila", "Maquila")],
                                    string="Tipo Programa", default="general", required=True, tracking=True)
    generic = fields.Boolean(string="Genérico")
    partner_id = fields.Many2one("res.partner", string="Cliente", check_company=True, ondelete="restrict")
    market_id = fields.Many2one("step.fruit.market", string="Mercado", ondelete="restrict")
    user_id = fields.Many2one("res.users", string="Vendedor", default=lambda self: self.env.user, check_company=True)
    line_ids = fields.One2many("step.nursery.sales.program.line", "program_id", string="Semanas por producto", copy=True)
    allowed_product_ids = fields.Many2many("product.product", compute="_compute_allowed_products")
    tray_qty = fields.Integer(string="Bandejas", compute="_compute_totals", store=True)
    plant_qty = fields.Integer(string="Plantas", compute="_compute_totals", store=True)
    amount_currency = fields.Monetary(string="Venta neta", compute="_compute_totals", store=True)

    sale_order_ids = fields.One2many("sale.order", "step_nursery_sales_program_id", string="Notas de venta",
                                    readonly=True, copy=False)
    sale_order_count = fields.Integer(string="Notas de venta", compute="_compute_fulfillment", compute_sudo=True)
    invoiced_plant_qty = fields.Float(string="Plantas facturadas equivalentes", compute="_compute_fulfillment", compute_sudo=True,
                                      digits="Product Unit of Measure")
    remaining_plant_qty = fields.Float(string="Plantas pendientes equivalentes", compute="_compute_fulfillment", compute_sudo=True,
                                       digits="Product Unit of Measure")
    fulfillment_pct = fields.Float(string="Cumplimiento (%)", compute="_compute_fulfillment", compute_sudo=True)
    fulfilled = fields.Boolean(string="Cumplido", compute="_compute_fulfillment", compute_sudo=True)
    fulfillment_detail = fields.Html(string="Cumplimiento por producto", compute="_compute_fulfillment", compute_sudo=True)

    _sql_constraints = [("program_version_unique", "UNIQUE(company_id, series_code, version)", "La versión ya existe."),
                        ("program_version_positive", "CHECK(version > 0)", "La versión debe ser positiva.")]

    def _compatible_cycles(self, product=None):
        self.ensure_one()
        cycles = self.env["step.nursery.cycle"]
        if not self.company_id or not self.species_id:
            return cycles
        domain = [
            ("company_id", "=", self.company_id.id),
            ("species_id", "in", self.species_id._nursery_program_species().ids),
            ("product_id", "!=", False),
        ]
        if product:
            domain.append(("product_id", "=", product.id))
        return cycles.search(domain)

    def _compatible_products(self):
        self.ensure_one()
        products = self.env["product.product"]
        if not self.company_id or not self.species_id:
            return products
        species = self.species_id._nursery_program_species()
        cycle_products = self._compatible_cycles().product_id
        return products.search([
            ("company_id", "in", [False, self.company_id.id]),
            ("sale_ok", "=", True),
            ("categ_id.step_nursery_maquila", "=", self.program_type == "maquila"),
            ("categ_id.step_nursery_consigned_seed", "=", False),
            "|", ("step_export_species_id", "in", species.ids),
            "&", ("step_export_species_id", "=", False), ("id", "in", cycle_products.ids),
        ])

    @api.depends("company_id", "species_id", "species_id.step_nursery_equivalent_species_id", "program_type")
    def _compute_allowed_products(self):
        for program in self:
            program.allowed_product_ids = program._compatible_products()

    @api.depends("line_ids.tray_qty", "line_ids.plant_qty", "line_ids.amount_currency")
    def _compute_totals(self):
        for program in self:
            program.tray_qty = sum(program.line_ids.mapped("tray_qty"))
            program.plant_qty = sum(program.line_ids.mapped("plant_qty"))
            program.amount_currency = sum(program.line_ids.mapped("amount_currency"))

    def _linked_commercial_orders(self):
        self.ensure_one()
        orders = self.env["sale.order"]
        if not self.company_id or not self.series_code or self.series_code == "Nuevo":
            return orders
        orders = orders.search([
            ("company_id", "=", self.company_id.id),
            ("step_nursery_sales_program_id.series_code", "=", self.series_code),
            ("step_nursery_generic_order", "=", False),
        ])
        return orders.filtered(lambda order: order._program_customer_matches(self))

    def _product_fulfillment(self, orders):
        self.ensure_one()
        planned = defaultdict(lambda: {"plants": 0, "units": 0, "bases": set()})
        for line in self.line_ids.filtered(lambda item: item.plant_qty > 0):
            target = planned[line.product_id]
            basis = line.cycle_id.quantity_basis
            target["plants"] += line.plant_qty
            target["units"] += line.tray_qty if basis == "trays" else line.plant_qty
            target["bases"].add(basis)
        invoiced = defaultdict(float)
        sale_lines = orders.order_line.filtered(
            lambda line: not line.display_type and line.product_id in planned)
        # A consolidated invoice can refer to more than one sales line. Count
        # each invoice line once, allocating shared lines by original quantities.
        for invoice_line in sale_lines.invoice_lines.filtered(
                lambda line: line.move_id.state == "posted"
                and line.move_id.move_type in ("out_invoice", "out_refund") and line.product_id in planned):
            product = invoice_line.product_id
            linked = invoice_line.sale_line_ids.filtered(lambda line: line.product_id == product)
            quantities = {line: max(0, line.product_uom._compute_quantity(
                line.product_uom_qty, product.uom_id, round=False)) for line in linked}
            total = sum(quantities.values())
            applicable = linked & sale_lines
            if total:
                share = sum(quantities[line] for line in applicable) / total
            elif linked:
                share = len(applicable) / len(linked)
            else:
                continue
            amount = invoice_line.product_uom_id._compute_quantity(invoice_line.quantity, product.uom_id, round=False)
            invoiced[product] += (-amount if invoice_line.move_id.move_type == "out_refund" else amount) * share
        return [(product, target["units"], invoiced[product], target["plants"] / target["units"], target["bases"])
                for product, target in planned.items() if target["units"] > 0]

    @api.depends("line_ids.plant_qty", "line_ids.tray_qty", "line_ids.product_id",
                 "line_ids.cycle_id.quantity_basis", "partner_id", "market_id", "generic",
                 "sale_order_ids.state", "sale_order_ids.partner_id", "sale_order_ids.step_nursery_market_id",
                 "sale_order_ids.order_line.product_id", "sale_order_ids.order_line.product_uom_qty",
                 "sale_order_ids.order_line.invoice_lines.quantity",
                 "sale_order_ids.order_line.invoice_lines.move_id.state",
                 "sale_order_ids.order_line.invoice_lines.move_id.move_type")
    def _compute_fulfillment(self):
        for program in self:
            orders = program._linked_commercial_orders()
            rows = program._product_fulfillment(orders)
            target = sum(planned * factor for _, planned, _, factor, _ in rows)
            remaining = sum(max(0, planned - actual) * factor for _, planned, actual, factor, _ in rows)
            credited = sum(min(planned, max(0, actual)) * factor for _, planned, actual, factor, _ in rows)
            program.sale_order_count = len(orders)
            program.invoiced_plant_qty = sum(actual * factor for _, _, actual, factor, _ in rows)
            program.remaining_plant_qty = remaining
            program.fulfillment_pct = 100 * credited / target if target else 0
            program.fulfilled = bool(rows) and all(
                float_compare(actual, planned, precision_rounding=product.uom_id.rounding) >= 0
                for product, planned, actual, _, _ in rows)
            cells = []
            for product, planned, actual, factor, bases in rows:
                unit = _("Bandejas") if bases == {"trays"} else _("Plantas") if bases == {"plants"} else _("Unidades comerciales")
                cells.append(Markup("<tr><td>{}</td><td>{}</td><td class='text-end'>{}</td><td class='text-end'>{}</td>"
                                    "<td class='text-end'>{}</td></tr>").format(
                    product.display_name, unit, formatLang(self.env, planned, digits=2),
                    formatLang(self.env, actual, digits=2),
                    formatLang(self.env, max(0, planned - actual), digits=2)))
            program.fulfillment_detail = Markup(
                "<table class='table table-sm'><thead><tr><th>{}</th><th>{}</th><th class='text-end'>{}</th>"
                "<th class='text-end'>{}</th><th class='text-end'>{}</th></tr></thead><tbody>{}</tbody></table>"
            ).format(_("Producto"), _("Unidad comercial"), _("Cantidad planificada"), _("Facturada neta"), _("Pendiente"),
                     Markup("").join(cells)) if cells else False

    def action_open_sale_orders(self):
        self.ensure_one()
        orders = self._linked_commercial_orders()
        return {"type": "ir.actions.act_window", "name": _("Notas de venta del programa"), "res_model": "sale.order",
                "view_mode": "list,form", "domain": [("id", "in", orders.ids)]}

    @api.onchange("generic", "partner_id")
    def _onchange_customer(self):
        if self.generic:
            self.partner_id = False
        elif self.partner_id:
            self.market_id = self.partner_id.step_export_market_id or self.market_id

    @api.onchange("company_id")
    def _onchange_company(self):
        if self.company_id:
            self.currency_id = self.company_id.currency_id
            self.warehouse_id = self.env["stock.warehouse"].search([("company_id", "=", self.company_id.id)], limit=1)

    def _weeks(self):
        self.ensure_one()
        if not self.date_start or not self.date_end or self.date_end < self.date_start:
            return []
        first = self.date_start - timedelta(days=self.date_start.weekday())
        return [first + timedelta(weeks=index) for index in range((self.date_end - first).days // 7 + 1)]

    @api.constrains("company_id", "date_start", "date_end", "generic", "partner_id", "species_id", "season_id", "program_type")
    def _check_program(self):
        for program in self:
            if not program.company_id.step_nursery_company or program.date_end < program.date_start:
                raise ValidationError(_("Seleccione una empresa de vivero y un período válido."))
            if program.generic and program.partner_id:
                raise ValidationError(_("Un programa genérico no lleva cliente."))
            if not program.generic and not program.partner_id and program.state != "created":
                raise ValidationError(_("Seleccione el cliente del programa comercial."))
            program.line_ids._check_program_line()

    @api.model_create_multi
    def create(self, vals_list):
        for values in vals_list:
            if values.get("state", "created") != "created" or (
                    self.env.context.get("nursery_program_flow") is not _PROGRAM_FLOW
                    and (values.get("series_code", "Nuevo") != "Nuevo" or values.get("version", 1) != 1)):
                raise AccessError(_("Utilice las acciones de revisión del programa."))
            if values.get("series_code", "Nuevo") == "Nuevo":
                values["series_code"] = self.env["ir.sequence"].with_company(
                    values.get("company_id", self.env.company.id)).next_by_code("step.nursery.sales.program")
        return super().create(vals_list)

    def write(self, values):
        protected = {"state", "series_code", "version", "previous_version_id"}
        if protected & values.keys() and self.env.context.get("nursery_program_flow") is not _PROGRAM_FLOW:
            raise AccessError(_("Utilice las acciones de revisión del programa."))
        business = {"name", "company_id", "warehouse_id", "season_id", "species_id", "date_start", "date_end",
                    "currency_id", "generic", "partner_id", "market_id", "user_id", "line_ids", "program_type"}
        if business & values.keys() and self.filtered(lambda program: program.state != "created"):
            raise UserError(_("Cree una versión nueva o vuelva a Creado para editar el programa."))
        return super().write(values)

    def _lock_series(self):
        self.ensure_one()
        self.env.cr.execute("SELECT id FROM step_nursery_sales_program WHERE company_id=%s AND series_code=%s ORDER BY id FOR UPDATE",
                            (self.company_id.id, self.series_code))
        versions = self.browse([row[0] for row in self.env.cr.fetchall()])
        versions.invalidate_recordset()
        return versions

    def _flow(self, state):
        self.with_context(nursery_program_flow=_PROGRAM_FLOW).write({"state": state})

    def action_validate(self):
        for program in self:
            if program.state != "created" or (not program.generic and not program.partner_id) or not program.line_ids.filtered(lambda line: line.tray_qty > 0):
                raise UserError(_("Complete el cliente cuando corresponda y al menos una semana con bandejas."))
            if program.generic and not program.market_id:
                raise UserError(_("Defina el mercado del programa genérico para asignar sus lotes a pedidos compatibles."))
            program._check_program()
            program._flow("validated")
        return True

    def action_draft(self):
        if any(program.state != "validated" for program in self):
            raise UserError(_("Solo un programa validado puede volver a Creado."))
        if self.sudo().sale_order_ids:
            raise UserError(_("Declare vigente el programa vinculado a notas de venta y cree una nueva versión para modificarlo."))
        self._flow("created")
        return True

    def action_current(self):
        for program in self:
            versions = program._lock_series()
            if program.state != "validated" or program.version != max(versions.mapped("version")):
                raise UserError(_("Valide la última versión antes de declararla vigente."))
            versions.filtered(lambda item: item.state == "current" and item != program)._flow("replaced")
            program._flow("current")
        return True

    def action_new_version(self):
        self.ensure_one()
        versions = self._lock_series()
        if self.state != "current" or versions.filtered(lambda item: item.version > self.version and item.state in ("created", "validated")):
            raise UserError(_("Cree una nueva versión desde el programa vigente, una por vez."))
        record = self.with_context(nursery_program_flow=_PROGRAM_FLOW).copy({"name": self.name, "series_code": self.series_code,
            "version": max(versions.mapped("version")) + 1, "previous_version_id": self.id})
        return {"type": "ir.actions.act_window", "res_model": self._name, "view_mode": "form", "res_id": record.id}

    @api.ondelete(at_uninstall=False)
    def _unlink_draft_program(self):
        if self.filtered(lambda program: program.state != "created"):
            raise UserError(_("El historial de programas validados o vigentes debe conservarse."))

    def action_add_product(self):
        self.ensure_one()
        if self.state != "created":
            raise UserError(_("Edite un programa en estado Creado."))
        return {"type": "ir.actions.act_window", "name": _("Agregar producto y semanas"),
                "res_model": "step.nursery.sales.program.generate", "view_mode": "form", "target": "new",
                "context": {"default_program_id": self.id}}


class NurserySalesProgramLine(models.Model):
    _name = "step.nursery.sales.program.line"
    _description = "Producto y semana de un programa de ventas"
    _order = "product_id, week_start, id"
    _check_company_auto = True

    program_id = fields.Many2one("step.nursery.sales.program", required=True, ondelete="cascade", index=True)
    company_id = fields.Many2one(related="program_id.company_id", store=True, index=True)
    state = fields.Selection(related="program_id.state", store=True, index=True)
    program_type = fields.Selection(related="program_id.program_type", store=True, index=True)
    season_id = fields.Many2one(related="program_id.season_id", store=True)
    species_id = fields.Many2one(related="program_id.species_id", store=True)
    partner_id = fields.Many2one(related="program_id.partner_id", store=True)
    market_id = fields.Many2one(related="program_id.market_id", store=True)
    currency_id = fields.Many2one(related="program_id.currency_id", store=True)
    company_currency_id = fields.Many2one(related="company_id.currency_id", store=True)
    product_id = fields.Many2one("product.product", string="Producto", required=True, check_company=True, ondelete="restrict")
    cycle_id = fields.Many2one("step.nursery.cycle", string="Ciclo", required=True, check_company=True, ondelete="restrict")
    week_start = fields.Date(string="Semana entrega", required=True, index=True)
    week_end = fields.Date(string="Término semana", compute="_compute_values", store=True)
    tray_qty = fields.Integer(string="Bandejas", default=0)
    plant_qty = fields.Integer(string="Plantas", compute="_compute_values", store=True)
    price_tray = fields.Monetary(string="Precio por bandeja")
    amount_currency = fields.Monetary(string="Venta neta", compute="_compute_values", store=True)
    amount_company = fields.Monetary(string="Venta neta en moneda compañía", currency_field="company_currency_id", compute="_compute_values", store=True)
    plan_ids = fields.One2many("step.nursery.plan", "program_line_id", string="Planes de siembra", readonly=True)

    _sql_constraints = [("program_product_week", "UNIQUE(program_id, product_id, week_start)", "El producto ya tiene esta semana."),
                        ("program_qty_price", "CHECK(tray_qty >= 0 AND price_tray >= 0)", "Revise bandejas y precio.")]

    @api.depends("program_id.name", "product_id.display_name", "week_start")
    def _compute_display_name(self):
        for line in self:
            line.display_name = f"{line.program_id.name} / {line.product_id.display_name} / {line.week_start or ''}"

    @api.depends("week_start", "tray_qty", "cycle_id.cells_per_tray", "price_tray", "currency_id", "company_currency_id", "company_id")
    def _compute_values(self):
        for line in self:
            line.week_end = line.week_start + timedelta(days=6) if line.week_start else False
            line.plant_qty = line.tray_qty * line.cycle_id.cells_per_tray
            line.amount_currency = line.tray_qty * line.price_tray
            line.amount_company = line.currency_id._convert(line.amount_currency, line.company_currency_id, line.company_id, line.week_start) if line.currency_id and line.company_currency_id and line.week_start else 0

    @api.constrains("program_id", "product_id", "cycle_id", "week_start", "tray_qty", "price_tray")
    def _check_program_line(self):
        for line in self:
            program = line.program_id
            cycle = line.cycle_id
            bases = program.line_ids.filtered(lambda other: other.product_id == line.product_id).cycle_id.mapped("quantity_basis")
            if len(set(bases)) > 1:
                raise ValidationError(_("Use la misma unidad comercial para un producto en todas las semanas del programa."))
            if (line.week_start not in program._weeks()
                    or line.product_id not in program._compatible_products()
                    or cycle not in program._compatible_cycles(line.product_id)
                    or line.tray_qty < 0 or line.price_tray < 0 or not isfinite(line.price_tray)):
                raise ValidationError(_("Use un producto del tipo y especie del programa, un ciclo compatible y una semana del período."))

    def _check_editable(self):
        if self.filtered(lambda line: line.program_id.state != "created"):
            raise UserError(_("Solo puede editar las semanas de un programa Creado."))

    @api.model_create_multi
    def create(self, vals_list):
        programs = self.env["step.nursery.sales.program"].browse(sorted({vals["program_id"] for vals in vals_list if vals.get("program_id")}))
        if programs.filtered(lambda program: program.state != "created"):
            raise UserError(_("Solo puede agregar semanas a un programa Creado."))
        return super().create(vals_list)

    def write(self, values):
        self._check_editable()
        return super().write(values)

    @api.ondelete(at_uninstall=False)
    def _unlink_created(self):
        self._check_editable()

    def _check_plan_source(self):
        self.ensure_one()
        if (not self.program_id.generic or self.program_id.program_type != "general"
                or self.program_id.state != "current" or not self.tray_qty):
            raise UserError(_("Use una semana con bandejas de un programa general genérico vigente."))
        if not self.program_id.market_id:
            raise UserError(_("Defina el mercado de la producción genérica en una versión vigente del programa."))

    def action_open_plan(self):
        self.ensure_one()
        self.check_access("read")
        if self.plan_ids:
            return {"type": "ir.actions.act_window", "res_model": "step.nursery.plan", "view_mode": "form", "res_id": self.plan_ids.id}
        self._check_plan_source()
        boms = self.env["mrp.bom"].search([("product_tmpl_id", "=", self.product_id.product_tmpl_id.id),
            ("type", "=", "normal"), ("company_id", "in", [False, self.company_id.id]),
            "|", ("product_id", "=", False), ("product_id", "=", self.product_id.id)])
        return {"type": "ir.actions.act_window", "name": _("Plan de siembra del programa"), "res_model": "step.nursery.plan",
                "view_mode": "form", "context": {"default_program_line_id": self.id, "default_cycle_id": self.cycle_id.id,
                                                     "default_bom_id": boms.id if len(boms) == 1 else False}}


class NurserySalesProgramGenerate(models.TransientModel):
    _name = "step.nursery.sales.program.generate"
    _description = "Generar semanas por producto"

    program_id = fields.Many2one("step.nursery.sales.program", required=True, readonly=True)
    allowed_product_ids = fields.Many2many(related="program_id.allowed_product_ids")
    product_id = fields.Many2one("product.product", string="Producto", required=True)
    allowed_cycle_ids = fields.Many2many("step.nursery.cycle", compute="_compute_cycles")
    cycle_id = fields.Many2one("step.nursery.cycle", string="Ciclo", required=True)
    cycle_season_id = fields.Many2one(related="cycle_id.season_id", string="Temporada del ciclo")
    distribution_mode = fields.Selection([("weekly", "Semanal"), ("monthly", "Mensual")],
                                         string="Distribución", default="weekly", required=True)
    month_week = fields.Selection([("1", "Primera"), ("2", "Segunda"), ("3", "Tercera"), ("4", "Cuarta")],
                                  string="Semana del mes", default="1", required=True)
    tray_qty = fields.Integer(string="Bandejas por período", default=0)
    currency_id = fields.Many2one(related="program_id.currency_id")
    price_tray = fields.Monetary(string="Precio por bandeja")

    @api.depends("program_id", "product_id", "program_id.species_id", "program_id.season_id", "program_id.program_type")
    def _compute_cycles(self):
        for wizard in self:
            wizard.allowed_cycle_ids = (wizard.program_id._compatible_cycles(wizard.product_id)
                                        if wizard.product_id in wizard.program_id.allowed_product_ids
                                        else self.env["step.nursery.cycle"])

    @api.onchange("product_id")
    def _onchange_product(self):
        current = self.allowed_cycle_ids.filtered(lambda cycle: cycle.season_id == self.program_id.season_id)
        preferred = current or self.allowed_cycle_ids
        self.cycle_id = preferred if len(preferred) == 1 else False

    def _generation_weeks(self):
        self.ensure_one()
        program = self.program_id
        weeks = program._weeks()
        if self.distribution_mode == "weekly":
            return weeks
        # Each monthly delivery is assigned to the selected Monday of the
        # calendar month, only when that Monday falls inside the program dates.
        month_week = int(self.month_week)
        return [week for week in weeks
                if program.date_start <= week <= program.date_end and (week.day - 1) // 7 + 1 == month_week]

    def action_generate(self):
        self.ensure_one()
        program = self.program_id
        program.check_access("write")
        program._lock_series()
        if program.state != "created":
            raise UserError(_("Edite un programa en estado Creado."))
        if self.product_id not in program._compatible_products() or self.cycle_id not in program._compatible_cycles(self.product_id):
            raise UserError(_("Seleccione un producto del tipo y especie del programa y configure su ciclo compatible."))
        weeks = self._generation_weeks()
        if not weeks:
            raise UserError(_("No hay entregas de la semana seleccionada dentro del período del programa."))
        existing = set(program.line_ids.filtered(lambda line: line.product_id == self.product_id).mapped("week_start"))
        values = [{"program_id": program.id, "product_id": self.product_id.id, "cycle_id": self.cycle_id.id,
                   "week_start": week, "tray_qty": self.tray_qty, "price_tray": self.price_tray}
                  for week in weeks if week not in existing]
        self.env["step.nursery.sales.program.line"].create(values)
        return {"type": "ir.actions.act_window_close"}


class NurseryProgramSaleOrder(models.Model):
    _inherit = "sale.order"

    step_nursery_sales_program_id = fields.Many2one(
        "step.nursery.sales.program", string="Programa de ventas", check_company=True,
        index=True, ondelete="restrict", copy=False, tracking=True)
    step_nursery_allowed_program_ids = fields.Many2many(
        "step.nursery.sales.program", compute="_compute_nursery_allowed_programs")

    def _program_customer_matches(self, program):
        self.ensure_one()
        if not self.company_id.step_nursery_company or self.step_nursery_generic_order or self.company_id != program.company_id:
            return False
        customer = self.partner_id.commercial_partner_id
        if not program.generic:
            return bool(customer and customer == program.partner_id.commercial_partner_id)
        market = self.partner_id.step_export_market_id or customer.step_export_market_id
        return bool(market and market == program.market_id
                    and (not self.step_nursery_market_id or self.step_nursery_market_id == market))

    def _program_products_match(self, program):
        self.ensure_one()
        products = self.order_line.filtered(lambda line: not line.display_type).product_id
        return not products or bool(products & program.line_ids.filtered(lambda line: line.plant_qty > 0).product_id)

    def _matching_nursery_programs(self):
        self.ensure_one()
        programs = self.env["step.nursery.sales.program"]
        if not self.company_id.step_nursery_company or self.step_nursery_generic_order or not self.partner_id:
            return programs
        return programs.search([("company_id", "=", self.company_id.id), ("state", "in", ["validated", "current"])]).filtered(
            lambda program: self._program_customer_matches(program) and self._program_products_match(program))

    @api.depends("company_id", "partner_id", "partner_id.step_export_market_id",
                 "step_nursery_market_id", "step_nursery_generic_order", "order_line.product_id",
                 "order_line.display_type", "step_nursery_sales_program_id")
    def _compute_nursery_allowed_programs(self):
        for order in self:
            programs = order._matching_nursery_programs()
            previous = order.step_nursery_sales_program_id
            if previous.state == "replaced" and order._program_customer_matches(previous) and order._program_products_match(previous):
                programs |= previous
            order.step_nursery_allowed_program_ids = programs

    @api.onchange("company_id", "partner_id", "step_nursery_market_id", "step_nursery_generic_order", "order_line")
    def _onchange_nursery_sales_program(self):
        if self.step_nursery_sales_program_id and self.step_nursery_sales_program_id not in self.step_nursery_allowed_program_ids:
            self.step_nursery_sales_program_id = False

    @api.constrains("step_nursery_sales_program_id", "partner_id", "company_id", "step_nursery_market_id",
                    "step_nursery_generic_order", "order_line")
    def _check_nursery_sales_program(self):
        for order in self.filtered("step_nursery_sales_program_id"):
            program = order.step_nursery_sales_program_id
            if (program.state not in ("validated", "current", "replaced")
                    or not order._program_customer_matches(program) or not order._program_products_match(program)):
                raise ValidationError(_("Seleccione un programa de vivero validado o vigente, del cliente o mercado y de los productos de la nota."))

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get("step_nursery_sales_program_id"):
                self._check_new_program(vals["step_nursery_sales_program_id"])
        return super().create(vals_list)

    def _check_new_program(self, program_id):
        program = self.env["step.nursery.sales.program"].browse(program_id)
        program.check_access("read")
        if program.state not in ("validated", "current"):
            raise ValidationError(_("Seleccione un programa validado o vigente."))

    def write(self, vals):
        if vals.get("step_nursery_sales_program_id") and any(
                order.step_nursery_sales_program_id.id != vals["step_nursery_sales_program_id"] for order in self):
            self._check_new_program(vals["step_nursery_sales_program_id"])
        return super().write(vals)

    def action_confirm(self):
        for order in self:
            if not order.step_nursery_sales_program_id and order._matching_nursery_programs():
                raise UserError(_("Seleccione el programa de ventas aplicable antes de confirmar la nota de venta."))
            order._check_nursery_sales_program()
        return super().action_confirm()


class NurseryProgramSaleLine(models.Model):
    _inherit = "sale.order.line"

    @api.constrains("order_id", "product_id", "display_type")
    def _check_nursery_program_products(self):
        self.order_id._check_nursery_sales_program()
