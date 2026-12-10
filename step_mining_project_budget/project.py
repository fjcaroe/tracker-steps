from odoo import _, api, fields, models
from odoo.exceptions import ValidationError


BUDGET_GROUP = "project.group_project_manager"
BUCKETS = [
    ("equipment", "Maquinaria"), ("truck", "Camiones"),
    ("labor", "Trabajadores"), ("expense", "Gastos y servicios"),
]


class Project(models.Model):
    _inherit = "project.project"

    mining_project = fields.Boolean(string="Proyecto de minería")
    mining_budget_date = fields.Date(
        string="Fecha de creación del presupuesto",
        help="Fecha efectiva del presupuesto. Las partidas pueden comenzar desde esta fecha.",
    )

    @api.model
    def default_get(self, field_names):
        values = super().default_get(field_names)
        if "mining_budget_date" in field_names and values.get("mining_project"):
            values.setdefault("mining_budget_date", fields.Date.context_today(self))
        return values

    @api.model_create_multi
    def create(self, values_list):
        for values in values_list:
            if values.get("mining_project", self.env.context.get("default_mining_project")):
                values.setdefault("mining_budget_date", fields.Date.context_today(self))
        return super().create(values_list)

    def write(self, values):
        if values.get("mining_project") and "mining_budget_date" not in values:
            undated = self.filtered(lambda project: not project.mining_budget_date)
            if undated:
                super(Project, undated).write(dict(values, mining_budget_date=fields.Date.context_today(self)))
                return super(Project, self - undated).write(values)
        return super().write(values)

    mining_contract_id = fields.Many2one(
        "sale.order", string="Contrato comercial", check_company=True,
        domain="[('company_id', '=', company_id), ('state', '=', 'sale')]",
        groups=BUDGET_GROUP,
    )
    mining_days = fields.Integer(string="Días del proyecto", compute="_compute_mining_days")
    mining_objective_ids = fields.One2many("step.mining.project.objective", "project_id",
                                          string="Objetivos específicos", groups=BUDGET_GROUP)
    mining_budget_line_ids = fields.One2many("step.mining.project.budget.line", "project_id",
                                            string="Partidas del presupuesto", groups=BUDGET_GROUP)
    mining_rate_id = fields.Many2one(
        "step.management.exchange.rate", string="Dólar presupuestario", ondelete="restrict",
        check_company=True, groups=BUDGET_GROUP,
    )
    mining_clp_id = fields.Many2one("res.currency", compute="_compute_mining_currencies", groups=BUDGET_GROUP)
    mining_usd_id = fields.Many2one("res.currency", compute="_compute_mining_currencies", groups=BUDGET_GROUP)
    mining_company_currency_id = fields.Many2one(related="company_id.currency_id", groups=BUDGET_GROUP)
    mining_quote = fields.Float(string="Pesos por dólar", compute="_compute_mining_quote",
                                digits=(16, 6), groups=BUDGET_GROUP)
    mining_total_clp = fields.Monetary(string="Presupuesto CLP", compute="_compute_mining_totals",
                                       currency_field="mining_clp_id", groups=BUDGET_GROUP)
    mining_total_usd = fields.Monetary(string="Presupuesto USD", compute="_compute_mining_totals",
                                       currency_field="mining_usd_id", groups=BUDGET_GROUP)

    @api.depends("date_start", "date")
    def _compute_mining_days(self):
        for project in self:
            project.mining_days = (
                (project.date - project.date_start).days + 1 if project.date_start and project.date else 0
            )

    def _compute_mining_currencies(self):
        self.mining_clp_id = self.env.ref("base.CLP")
        self.mining_usd_id = self.env.ref("base.USD")

    @api.constrains("mining_contract_id", "company_id")
    def _check_mining_contract(self):
        for project in self.sudo().filtered("mining_contract_id"):
            if project.mining_contract_id.company_id != project.company_id:
                raise ValidationError(_("Seleccione un contrato comercial de la empresa del proyecto."))

    @api.constrains("mining_rate_id", "company_id")
    def _check_mining_rate(self):
        for project in self.sudo().filtered("mining_rate_id"):
            rate = project.mining_rate_id
            currencies = project.mining_clp_id | project.mining_usd_id
            company_currency = project.company_id.currency_id
            if (rate.company_id != project.company_id or company_currency not in currencies
                    or rate.currency_id not in currencies - company_currency):
                raise ValidationError(_("Seleccione una tasa CLP/USD de la empresa del proyecto."))

    @api.depends("mining_rate_id.company_value_per_unit", "mining_rate_id.currency_id",
                 "mining_rate_id.active", "company_id.currency_id")
    def _compute_mining_quote(self):
        for project in self:
            rate = project.mining_rate_id
            value = rate.company_value_per_unit if rate.active else 0
            project.mining_quote = 1 / value if value and rate.currency_id == project.mining_clp_id else value

    @api.depends("mining_budget_line_ids.amount", "mining_quote", "company_id.currency_id")
    def _compute_mining_totals(self):
        for project in self:
            amounts = project.mining_budget_line_ids.mapped("amount")
            total = sum(amounts)
            company_currency = project.company_id.currency_id
            quote = project.mining_quote
            project.mining_total_clp = total if company_currency == project.mining_clp_id else total * quote
            project.mining_total_usd = total if company_currency == project.mining_usd_id else total / quote if quote else 0

    @api.constrains("mining_project", "date_start", "date", "company_id", "mining_budget_date")
    def _check_mining_plan(self):
        for project in self.filtered("mining_project"):
            if not project.mining_budget_date or project.mining_budget_date > fields.Date.context_today(project):
                raise ValidationError(_("La fecha del presupuesto es obligatoria y debe ser hoy o anterior."))
        self.sudo().mining_budget_line_ids._check_plan()


class Task(models.Model):
    _inherit = "project.task"

    mining_project = fields.Boolean(related="project_id.mining_project")
    mining_budget_line_ids = fields.One2many("step.mining.project.budget.line", "task_id",
                                            string="Partidas del presupuesto", groups=BUDGET_GROUP)

    @api.constrains("project_id")
    def _check_mining_budget_project(self):
        self.sudo().mining_budget_line_ids._check_plan()

    @api.model
    def _get_view(self, view_id=None, view_type="form", **options):
        arch, view = super()._get_view(view_id, view_type, **options)
        if view_type == "form" and arch.xpath("//field[@name='mining_project']"):
            for node in arch.xpath("//field[@name='grupo_variedad_id' or @name='variedad_id']"):
                original = node.get("invisible")
                node.set("invisible", f"({original}) or mining_project" if original else "mining_project")
        return arch, view


class ProjectObjective(models.Model):
    _name = "step.mining.project.objective"
    _description = "Objetivo específico de proyecto minero"
    _check_company_auto = True

    project_id = fields.Many2one("project.project", string="Proyecto", required=True, ondelete="cascade", index=True)
    company_id = fields.Many2one(related="project_id.company_id", store=True, index=True)
    name = fields.Char(string="Objetivo", required=True)
    uom_id = fields.Many2one("uom.uom", string="Unidad de medida", required=True)
    quantity = fields.Float(string="Cantidad", required=True)
    notes = fields.Char(string="Notas")

    _sql_constraints = [("quantity_nonnegative", "CHECK(quantity >= 0)", "La cantidad debe ser positiva o cero.")]


class BudgetLine(models.Model):
    _name = "step.mining.project.budget.line"
    _description = "Partida de presupuesto minero"
    _order = "date_start, id"
    _check_company_auto = True

    project_id = fields.Many2one(related="task_id.project_id", store=True, index=True)
    company_id = fields.Many2one(related="task_id.project_id.company_id", store=True, index=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    task_id = fields.Many2one("project.task", string="Tarea / Labor", required=True, ondelete="cascade",
                              check_company=True, index=True)
    kind = fields.Selection(BUCKETS, string="Concepto", required=True)
    category_id = fields.Many2one("fleet.vehicle.model.category", string="Categoría de maquinaria")
    job_id = fields.Many2one("hr.job", string="Cargo", check_company=True)
    product_id = fields.Many2one("product.product", string="Producto de costo", required=True, check_company=True)
    uom_id = fields.Many2one(related="product_id.uom_id", string="Unidad de costo")
    date_start = fields.Date(string="Inicio", required=True)
    date_end = fields.Date(string="Término", required=True)
    days = fields.Integer(string="Días", compute="_compute_quantity")
    unit = fields.Selection([("hour", "Hora"), ("day", "Día"), ("km", "Kilómetro")],
                            string="Base de operación", default="hour")
    count = fields.Float(string="Cantidad diaria", default=1, required=True)
    shifts = fields.Float(string="Turnos por día", default=1, required=True)
    hours = fields.Float(string="Horas por turno", default=1, required=True)
    trips = fields.Float(string="Viajes por turno", default=1, required=True)
    distance = fields.Float(string="Km por viaje", default=1, required=True)
    usage = fields.Float(string="Unidades de costo por unidad de operación", default=1, required=True)
    operation_quantity = fields.Float(string="Operación total", compute="_compute_quantity")
    quantity = fields.Float(string="Cantidad presupuestada", compute="_compute_quantity")
    unit_cost = fields.Monetary(string="Costo unitario Odoo", compute="_compute_amount")
    amount = fields.Monetary(string="Subtotal", compute="_compute_amount")

    _sql_constraints = [
        ("ordered_dates", "CHECK(date_end >= date_start)", "El término debe ser posterior o igual al inicio."),
        ("positive_inputs", "CHECK(count >= 0 AND shifts > 0 AND hours > 0 AND trips > 0 AND distance > 0 AND usage > 0)",
         "Ingrese cantidades no negativas y factores de operación positivos."),
    ]

    @api.depends("date_start", "date_end", "kind", "unit", "count", "shifts", "hours", "trips", "distance", "usage")
    def _compute_quantity(self):
        for line in self:
            line.days = (line.date_end - line.date_start).days + 1 if line.date_start and line.date_end else 0
            base = line.count * line.days
            if line.kind == "labor":
                base *= line.shifts
            elif line.kind in ("equipment", "truck"):
                if line.unit == "hour":
                    base *= line.shifts * line.hours
                elif line.unit == "km":
                    base *= line.shifts * line.trips * line.distance
            line.operation_quantity = base
            line.quantity = base * line.usage

    @api.depends("product_id.standard_price", "company_id", "quantity")
    def _compute_amount(self):
        for line in self:
            product = line.product_id.with_company(line.company_id) if line.company_id else line.product_id
            line.unit_cost = product.standard_price
            line.amount = line.currency_id.round(line.quantity * line.unit_cost) if line.currency_id else 0

    @api.constrains("task_id", "date_start", "date_end", "kind", "category_id", "job_id", "unit")
    def _check_plan(self):
        projects = self.sudo().task_id.project_id
        if projects:
            # Serialize edits to the effective date with writes to budget lines.
            self.env.cr.execute("SELECT id FROM project_project WHERE id=ANY(%s) ORDER BY id FOR NO KEY UPDATE",
                                [projects.ids])
            self.env.cr.execute("UPDATE project_project SET write_date=write_date WHERE id=ANY(%s)", [projects.ids])
        for line in self:
            project = line.task_id.project_id
            if not (project.mining_project and project.company_id
                    and project.company_id.currency_id in (self.env.ref("base.CLP") | self.env.ref("base.USD"))):
                raise ValidationError(_("La tarea debe pertenecer a un proyecto minero con empresa en CLP o USD."))
            if project.mining_budget_date and line.date_start < project.mining_budget_date:
                raise ValidationError(_("La partida no puede comenzar antes de la fecha del presupuesto."))
            if (project.date_start and line.date_start < project.date_start
                    or project.date and line.date_end > project.date):
                raise ValidationError(_("La partida debe quedar dentro de las fechas del proyecto."))
            if line.kind in ("equipment", "truck") and not (line.category_id and line.unit):
                raise ValidationError(_("Seleccione una categoría y base de operación."))
            if line.kind == "labor" and not line.job_id:
                raise ValidationError(_("Seleccione el cargo de los trabajadores."))
