from odoo import _, api, fields, models
from odoo.exceptions import ValidationError


_MINING_ODOMETER = object()


class FleetOdometer(models.Model):
    _inherit = "fleet.vehicle.odometer"

    @api.model_create_multi
    def create(self, vals_list):
        if self.env.context.get("_step_mining_odometer") is _MINING_ODOMETER:
            # Fleet's odometer driver is a writable related contact field.
            # The mining operator is already stored on the equipment log line.
            vals_list = [{key: value for key, value in vals.items() if key != "driver_id"} for vals in vals_list]
        return super().create(vals_list)


class FleetCategory(models.Model):
    _inherit = "fleet.vehicle.model.category"

    step_mining_vehicle_kind = fields.Selection(
        [("machine", "Maquinaria"), ("truck", "Camión"), ("pickup", "Camioneta")],
        string="Uso en minería",
    )


class MachineryLog(models.Model):
    _inherit = "step.hrs.machinery"

    step_mining_work = fields.Boolean(string="Registro de minería", index=True)
    step_mining_project_id = fields.Many2one(
        "project.project", string="Proyecto", check_company=True, ondelete="restrict", index=True,
    )

    step_mining_cost_line_ids = fields.One2many(
        related="hrs_machinery_line", string="Líneas de costeo", readonly=True,
    )

    def write(self, vals):
        if "step_mining_work" in vals and any(item.step_mining_work != vals["step_mining_work"] for item in self):
            raise ValidationError(_("El tipo de registro de maquinaria se define al crearlo."))
        result = super().write(vals)
        if "company_id" in vals:
            self.hrs_machinery_line._check_mining_line()
        return result

    @api.constrains("company_id", "step_mining_work", "step_mining_project_id")
    def _check_mining_project(self):
        for record in self.filtered("step_mining_work"):
            project = record.step_mining_project_id
            if not (record.company_id.step_mining_company and project.sudo().mining_project
                    and project.company_id == record.company_id):
                raise ValidationError(_("Seleccione un proyecto minero de la compañía del registro."))

    def _debit_analytic_distribution(self, line):
        if not self.step_mining_work:
            return super()._debit_analytic_distribution(line)
        return self._distribution(self.temp_id.cost_id, line.cost_id, line.step_mining_activity_id)

    def action_listo(self):
        mining = self.filtered("step_mining_work")
        mining._check_mining_project()
        mining.hrs_machinery_line._check_mining_line()
        return super().action_listo()


class MachineryLogLine(models.Model):
    _inherit = "step.hrs.machinery.line"

    step_mining_category_id = fields.Many2one(
        "fleet.vehicle.model.category", string="Categoría de maquinaria", ondelete="restrict",
    )
    step_mining_vehicle_kind = fields.Selection(related="step_mining_category_id.step_mining_vehicle_kind")
    step_mining_task_id = fields.Many2one(
        "product.product", string="Labor", check_company=True, ondelete="restrict",
    )
    step_mining_activity_id = fields.Many2one(related="step_mining_task_id.actividad_id", string="Actividad",
                                             store=True)
    step_mining_product_id = fields.Many2one(
        "product.product", string="Producto trasladado", check_company=True, ondelete="restrict",
    )
    step_mining_uom_id = fields.Many2one(related="step_mining_product_id.uom_id", string="Unidad de medida")
    step_mining_quantity = fields.Float(string="Cantidad", digits="Product Unit of Measure")
    step_mining_kilometers = fields.Float(string="Kilómetros", compute="_compute_mining_kilometers")
    step_mining_usd_id = fields.Many2one("res.currency", compute="_compute_mining_usd")
    step_mining_fuel_usd = fields.Monetary(
        string="Combustible USD", currency_field="step_mining_usd_id", compute="_compute_mining_usd",
    )
    step_mining_oil_usd = fields.Monetary(
        string="Aceite y lubricantes USD", currency_field="step_mining_usd_id", compute="_compute_mining_usd",
    )
    step_mining_spare_usd = fields.Monetary(
        string="Repuestos USD", currency_field="step_mining_usd_id", compute="_compute_mining_usd",
    )
    step_mining_corrective_usd = fields.Monetary(
        string="Mantención correctiva USD", currency_field="step_mining_usd_id", compute="_compute_mining_usd",
    )
    step_mining_labor_usd = fields.Monetary(
        string="Mano de obra USD", currency_field="step_mining_usd_id", compute="_compute_mining_usd",
    )
    step_mining_rental_usd = fields.Monetary(
        string="Arriendo USD", currency_field="step_mining_usd_id", compute="_compute_mining_usd",
    )
    step_mining_preventive_usd = fields.Monetary(
        string="Mantención preventiva USD", currency_field="step_mining_usd_id", compute="_compute_mining_usd",
    )
    step_mining_depreciation_usd = fields.Monetary(
        string="Depreciación USD", currency_field="step_mining_usd_id", compute="_compute_mining_usd",
    )
    step_mining_cost_usd = fields.Monetary(
        string="Costo total USD", currency_field="step_mining_usd_id", compute="_compute_mining_usd",
    )
    step_mining_hour_cost_usd = fields.Monetary(
        string="Costo por hora USD", currency_field="step_mining_usd_id", compute="_compute_mining_usd",
    )

    @api.model_create_multi
    def create(self, vals_list):
        registers = self.env["step.hrs.machinery"].browse(
            list({vals["machinery_id"] for vals in vals_list if vals.get("machinery_id")})
        )
        mining_ids = set(registers.filtered("step_mining_work").ids)
        if not mining_ids:
            return super().create(vals_list)
        mining, other = [], []
        for index, vals in enumerate(vals_list):
            bucket = mining if vals.get("machinery_id") in mining_ids else other
            bucket.append((index, vals))
        created = {}
        for entries, model in ((mining, self.with_context(_step_mining_odometer=_MINING_ODOMETER)), (other, self)):
            if entries:
                records = super(MachineryLogLine, model).create([vals for _, vals in entries])
                created.update((index, record.id) for (index, _), record in zip(entries, records))
        return self.browse([created[index] for index in range(len(vals_list))])

    @api.depends("step_mining_vehicle_kind", "odometer_init", "odometer_end")
    def _compute_mining_kilometers(self):
        for line in self:
            line.step_mining_kilometers = (
                max(0, line.odometer_end - line.odometer_init)
                if line.step_mining_vehicle_kind in ("truck", "pickup") and line.odometer_end else 0
            )

    @api.depends(
        "company_id", "currency_id", "date", "fuel_total_cost", "oil_total_cost", "spare_total_cost",
        "corrective_total_cost", "labor_total_cost", "rental_total_cost", "preventive_total_cost",
        "depreciation_total_cost", "total_machine_cost", "total_hour_cost",
    )
    def _compute_mining_usd(self):
        usd = self.env.ref("base.USD")
        amounts = {
            "step_mining_fuel_usd": "fuel_total_cost",
            "step_mining_oil_usd": "oil_total_cost",
            "step_mining_spare_usd": "spare_total_cost",
            "step_mining_corrective_usd": "corrective_total_cost",
            "step_mining_labor_usd": "labor_total_cost",
            "step_mining_rental_usd": "rental_total_cost",
            "step_mining_preventive_usd": "preventive_total_cost",
            "step_mining_depreciation_usd": "depreciation_total_cost",
            "step_mining_cost_usd": "total_machine_cost",
            "step_mining_hour_cost_usd": "total_hour_cost",
        }
        for line in self:
            line.step_mining_usd_id = usd
            rate = (
                line.currency_id._convert(1.0, usd, line.company_id, line.date, round=False)
                if line.currency_id and line.company_id and line.date else 0
            )
            for target, source in amounts.items():
                line[target] = usd.round(line[source] * rate)

    @api.onchange("step_mining_category_id")
    def _onchange_step_mining_category(self):
        for line in self:
            if line.machinery_ids.category_id != line.step_mining_category_id:
                line.machinery_ids = False
                line.odometer_init = 0
                line.odometer_end = 0
                line.hrs_maquina = 0
            line.employee_id = False
            if line.step_mining_vehicle_kind != "truck":
                line.step_mining_product_id = False
                line.step_mining_quantity = 0

    @api.onchange("odometer_init", "odometer_end", "step_mining_category_id")
    def _onchange_odometer(self):
        hourly = self.filtered(
            lambda line: not line.step_mining_category_id or line.step_mining_vehicle_kind == "machine"
        )
        return super(MachineryLogLine, hourly)._onchange_odometer()

    def _apply_standard_cost(self):
        for line in self.filtered(lambda item: item.machinery_id.step_mining_work):
            if line.step_mining_vehicle_kind in ("truck", "pickup") and line.hrs_maquina <= 0:
                raise ValidationError(_("Indique las horas efectivas del vehículo para ejecutar el costeo."))
        return super()._apply_standard_cost()

    @api.constrains("machinery_id", "machinery_ids", "step_mining_category_id", "employee_id",
                    "step_mining_task_id", "step_mining_product_id", "step_mining_quantity")
    def _check_mining_line(self):
        for line in self.filtered(lambda item: item.machinery_id.step_mining_work):
            kind = line.step_mining_vehicle_kind
            employee = line.employee_id.sudo()
            if not kind or line.machinery_ids.category_id != line.step_mining_category_id:
                raise ValidationError(_("Seleccione una maquinaria de la categoría indicada."))
            if line.machinery_ids.company_id and line.machinery_ids.company_id != line.company_id:
                raise ValidationError(_("La maquinaria pertenece a otra compañía."))
            if (employee.company_id != line.company_id or not
                    (employee.step_mining_operator if kind == "machine" else employee.step_mining_driver)):
                raise ValidationError(_("Seleccione un empleado habilitado de la compañía del registro."))
            if not (line.step_mining_task_id.is_labor and line.step_mining_task_id.step_mining_task):
                raise ValidationError(_("Seleccione una labor marcada como tarea de minería."))
            if kind == "truck":
                if not line.step_mining_product_id or not (0 < line.step_mining_quantity < float("inf")):
                    raise ValidationError(_("Indique un producto y una cantidad positiva para el traslado."))
            elif line.step_mining_product_id or line.step_mining_quantity:
                raise ValidationError(_("El producto trasladado y la cantidad se registran solo para camiones."))
