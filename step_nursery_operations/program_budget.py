from collections import defaultdict
from math import ceil

from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import format_amount, formatLang


class NurseryProgramBudgetLine(models.Model):
    _inherit = "step.nursery.sales.program.line"

    def _budget_recipe(self):
        self.ensure_one()
        cycle_bom = self.cycle_id.operation_ids.bom_id
        recipes = self.env["mrp.bom"].search([
            ("product_tmpl_id", "=", self.product_id.product_tmpl_id.id),
            ("type", "=", "normal"),
            ("company_id", "in", [False, self.company_id.id]),
            "|", ("product_id", "=", False), ("product_id", "=", self.product_id.id),
        ])
        compatible_cycle_bom = cycle_bom & recipes
        if compatible_cycle_bom:
            return compatible_cycle_bom
        if len(recipes) != 1:
            return self.env["mrp.bom"]
        return recipes

    def _budget_values(self):
        """Estimate the same manufacturing quantity as the sowing plan, without creating one."""
        self.ensure_one()
        line = self.with_company(self.company_id)
        bom = line._budget_recipe()
        if not bom:
            raise UserError(_("Defina una receta inequívoca para %s en el ciclo del programa.", line.product_id.display_name))
        cycle = line.cycle_id
        if cycle.quantity_basis == "trays":
            trays = line.tray_qty
            quantity = trays
        else:
            required = ceil(round(line.plant_qty * (1 + cycle.extra_pct / 100), 6))
            trays = ceil(required / cycle.cells_per_tray)
            quantity = trays * cycle.cells_per_tray
        unit = self.env.ref("uom.product_uom_unit")
        factor = unit._compute_quantity(quantity, bom.product_uom_id, round=False) / bom.product_qty
        components = bom.explode(line.product_id, factor, picking_type=line.program_id.warehouse_id.manu_type_id)[1]
        materials = defaultdict(float)
        for component, data in components:
            product = component.product_id
            materials[product] += component.product_uom_id._compute_quantity(data["qty"], product.uom_id, round=False)
        location = line.program_id.warehouse_id.manu_type_id.default_location_src_id or line.program_id.warehouse_id.lot_stock_id
        material_rows = [
            (product, location, quantity, product.step_export_budget_cost, quantity * product.step_export_budget_cost)
            for product, quantity in materials.items() if quantity
        ]
        stages = [
            (operation, trays * operation.step_nursery_standard_tray_cost)
            for operation in bom.operation_ids.sorted("sequence")
            if not operation._skip_operation_line(line.product_id)
        ]
        return material_rows, stages


class NurseryProgramBudget(models.Model):
    _inherit = "step.nursery.sales.program"

    budget_result = fields.Html(string="Resultado", compute="_compute_budget_sheets", groups="account.group_account_user")
    budget_materials = fields.Html(string="Materiales", compute="_compute_budget_sheets", groups="account.group_account_user")

    @api.depends("line_ids.tray_qty", "line_ids.plant_qty", "line_ids.price_tray", "line_ids.cycle_id",
                 "line_ids.product_id", "currency_id", "warehouse_id", "line_ids.week_start")
    def _compute_budget_sheets(self):
        for program in self:
            program.budget_result = program.budget_materials = False
            if not self.env.user.has_group("step_nursery_operations.group_nursery_operator"):
                continue
            stages = defaultdict(float)
            materials = defaultdict(lambda: [0.0, 0.0])
            warnings = set()
            material_total = 0.0
            for line in program.line_ids.filtered("tray_qty"):
                try:
                    component_rows, stage_rows = line._budget_values()
                except UserError as error:
                    warnings.add(str(error))
                    continue
                cycle_recipe = line.cycle_id.operation_ids.bom_id
                if cycle_recipe and cycle_recipe != line._budget_recipe():
                    warnings.add(_("El ciclo de %s tiene etapas de otra receta. Se usa la receta del producto.",
                                   line.product_id.display_name))
                for product, location, quantity, cost, amount in component_rows:
                    totals = materials[product, location]
                    totals[0] += quantity
                    converted = program.company_id.currency_id._convert(
                        amount, program.currency_id, program.company_id, line.week_start, round=False)
                    totals[1] += converted
                    material_total += converted
                    if not cost:
                        warnings.add(_("Revise el costo presupuesto del material %s.", product.display_name))
                for operation, amount in stage_rows:
                    stages[operation] += program.company_id.currency_id._convert(
                        amount, program.currency_id, program.company_id, line.week_start, round=False)
            warning = Markup("").join(Markup("<p class='text-warning mb-1'>{}</p>").format(message)
                                      for message in sorted(warnings))
            result = [
                (_("Venta neta"), program.amount_currency),
                (_("Materiales"), material_total),
            ]
            result.extend((operation.name, amount) for operation, amount in stages.items())
            total = material_total + sum(stages.values())
            margin = program.amount_currency - total
            result.extend([(_("Total costos"), total), (_("Margen"), margin)])
            rows = []
            for name, amount in result:
                rows.append((name, formatLang(self.env, amount / program.tray_qty, digits=2) if program.tray_qty else "—",
                             format_amount(self.env, amount, program.currency_id)))
            percent = formatLang(self.env, 100 * margin / program.amount_currency, digits=2) + " %" if program.amount_currency else "—"
            rows.append((_("Margen (%)"), percent, percent))
            program.budget_result = warning + program._budget_table(
                (_("Concepto o etapa"), _("Unitario estándar"), _("Total estándar")), rows)
            rows = []
            for (product, location), (quantity, amount) in sorted(materials.items(), key=lambda item: item[0][0].display_name):
                rows.append((product.display_name, location.display_name, product.uom_id.name,
                             formatLang(self.env, amount / quantity, digits=4),
                             formatLang(self.env, quantity, digits=2), format_amount(self.env, amount, program.currency_id)))
            program.budget_materials = warning + program._budget_table(
                (_("Producto"), _("Origen"), _("UdM"), _("Costo unitario (presupuesto)"),
                 _("Consumo estándar"), _("Costo estándar")), rows)

    def _budget_table(self, headers, rows):
        header = Markup("").join(Markup("<th>{}</th>").format(column) for column in headers)
        body = Markup("").join(Markup("<tr>{}</tr>").format(
            Markup("").join(Markup("<td>{}</td>").format(value) for value in row)) for row in rows)
        return Markup("<div class='table-responsive'><table class='table table-sm'><thead><tr>{}</tr></thead>"
                      "<tbody>{}</tbody></table></div>").format(header, body)


class NurseryProgramMaterialTotals(models.TransientModel):
    _inherit = "step.nursery.budget.line"

    @api.model
    def _read_group(self, domain, groupby=(), aggregates=(), having=(), offset=0, limit=None, order=None):
        groupby, aggregates = tuple(groupby), tuple(aggregates)
        if "quantity:sum" not in aggregates or "uom_id" in groupby:
            return super()._read_group(domain, groupby, aggregates, having, offset, limit, order)

        # Only program materials have both a program week and a component unit.
        # The pivot requests grand totals even with units visible in its rows.
        checks = ("program_line_id:count_distinct", "uom_id:count_distinct")
        requested = aggregates + tuple(check for check in checks if check not in aggregates)
        groups = super()._read_group(domain, groupby, requested, having, offset, limit, order)
        week_count, unit_count = (len(groupby) + requested.index(check) for check in checks)
        quantity = len(groupby) + aggregates.index("quantity:sum")
        result = []
        for row in groups:
            values = list(row[:len(groupby) + len(aggregates)])
            if row[week_count] and row[unit_count] > 1:
                values[quantity] = False
            result.append(tuple(values))
        return result
