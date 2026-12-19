from datetime import timedelta
from math import isfinite

from odoo import _, Command, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError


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
    tray_qty = fields.Integer(string="Bandejas por semana", default=0)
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

    def action_generate(self):
        self.ensure_one()
        program = self.program_id
        program.check_access("write")
        program._lock_series()
        if self.product_id not in program._compatible_products() or self.cycle_id not in program._compatible_cycles(self.product_id):
            raise UserError(_("Seleccione un producto del tipo y especie del programa y configure su ciclo compatible."))
        existing = set(program.line_ids.filtered(lambda line: line.product_id == self.product_id).mapped("week_start"))
        values = [{"program_id": program.id, "product_id": self.product_id.id, "cycle_id": self.cycle_id.id,
                   "week_start": week, "tray_qty": self.tray_qty, "price_tray": self.price_tray}
                  for week in program._weeks() if week not in existing]
        self.env["step.nursery.sales.program.line"].create(values)
        return {"type": "ir.actions.act_window_close"}
