from collections import defaultdict

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.tools import format_amount, formatLang


SALES_FIELDS = ("planned_sales", "confirmed_sales", "invoiced_sales",
                "planned_plants", "confirmed_plants", "invoiced_plants")
COST_FIELDS = ("planned_cost", "planned_plants", "planned_trays",
               "actual_cost", "actual_trays", "actual_plants")


class NurseryHomeDashboard(models.TransientModel):
    _inherit = "step.nursery.operational.panel"

    @api.model
    def _home_period(self, date_from, date_to):
        today = fields.Date.context_today(self)
        first = fields.Date.to_date(date_from) if date_from else fields.Date.start_of(today, "month")
        last = fields.Date.to_date(date_to) if date_to else today
        if first > last:
            raise UserError(_("La fecha Desde debe ser anterior o igual a Hasta."))
        return first, last

    @api.model
    def _home_species(self, species):
        principal = species.step_nursery_equivalent_species_id | species.filtered(
            lambda item: not item.step_nursery_equivalent_species_id)
        return principal if len(principal) == 1 else self.env["step.especie"]

    @api.model
    def _home_catalog(self, species_id=False):
        company = self.env.company
        cycles = self.env["step.nursery.cycle"].search([("company_id", "=", company.id)])
        programs = self.env["step.nursery.sales.program"].search([("company_id", "=", company.id)])
        products = self.env["product.product"].search([
            ("company_id", "in", [False, company.id]), ("step_export_species_id", "!=", False),
        ])
        crops = cycles.species_id | programs.species_id | products.step_export_species_id
        species = crops.step_nursery_equivalent_species_id | crops.filtered(
            lambda item: not item.step_nursery_equivalent_species_id)
        selected = self.env["step.especie"].browse(int(species_id)) if species_id else species.browse()
        if selected and selected not in species:
            raise UserError(_("Seleccione una especie disponible en la empresa de vivero."))
        return cycles.grouped("product_id"), selected, [
            {"id": item.id, "name": item.display_name} for item in species.sorted("display_name")]

    @api.model
    def _home_product_profile(self, product, cycles):
        species = self._home_species(cycles.species_id) or self._home_species(product.step_export_species_id)
        factors = {cycle.cells_per_tray if cycle.quantity_basis == "trays" else 1 for cycle in cycles}
        if len(factors) == 1:
            factor = factors.pop()
        elif not factors and product.uom_id.step_quality_basis == "plant":
            factor = 1
        else:
            factor = None
        return species, factor

    @api.model
    def _home_line_cycles(self, line, plans, cycles):
        source = plans.get(line, self.env["step.nursery.plan"]).cycle_id
        if not source:
            source = line.order_id.step_nursery_sales_program_id.line_ids.filtered(
                lambda item: item.product_id == line.product_id).cycle_id
        return source or cycles.get(line.product_id, self.env["step.nursery.cycle"])

    @api.model
    def _home_plant_qty(self, quantity, uom, factor):
        if factor is None:
            return None
        unit = self.env.ref("uom.product_uom_unit")
        if uom.category_id == unit.category_id:
            return uom._compute_quantity(quantity, unit, round=False) * factor
        if uom.step_quality_basis in ("tray", "plant"):
            return quantity * (factor if uom.step_quality_basis == "tray" else 1)
        return None

    @api.model
    def _home_mo_rows(self, first, last, cycles, selected):
        start, stop = self._utc_bounds(first, last)
        orders = self.env["mrp.production"].search([
            ("company_id", "=", self.env.company.id), ("state", "!=", "cancel"),
            ("step_is_nursery_manufacturing", "=", True), ("date_start", ">=", start),
            ("date_start", "<", stop),
        ], order="date_start, id")
        rows = []
        for order in orders:
            source = order.step_nursery_plan_ids.cycle_id or cycles.get(
                order.product_id, self.env["step.nursery.cycle"])
            species, factor = self._home_product_profile(order.product_id, source)
            if selected and species != selected:
                continue
            plants = self._home_plant_qty(order.product_qty, order.product_uom_id, factor)
            trays = order.step_nursery_standard_trays
            # Seed-custody preparation produces seed inventory, not plants.
            if order.product_id.categ_id.step_nursery_consigned_seed:
                plants = 0
            if source and set(source.mapped("quantity_basis")) == {"trays"}:
                trays = self._home_plant_qty(order.product_qty, order.product_uom_id, 1)
            work = order.workorder_ids.filtered(lambda item: item.state != "cancel")
            rows.append({
                "id": order.id, "name": order.name, "product": order.product_id.display_name,
                "species_id": species.id or False, "species": species.display_name or _("Sin especie"),
                "actual_trays": trays, "actual_plants": plants,
                "actual_cost": sum(item._cal_cost() for item in work),
                "standard_cost": order.step_nursery_standard_total,
            })
        return rows

    @api.model
    def _home_sum(self, rows, keys):
        return {key: (sum(row[key] for row in rows) if all(row[key] is not None for row in rows) else None)
                for key in keys}

    @api.model
    def _home_add(self, row, key, amount):
        row[key] = None if amount is None or row[key] is None else row[key] + amount

    @api.model
    def _home_ratio(self, numerator, denominator):
        return numerator / denominator if numerator is not None and denominator else None

    @api.model
    def _home_display(self, value, digits=0, scale=1):
        return formatLang(self.env, value / scale, digits=digits) if value is not None else "—"

    @api.model
    def _home_percent(self, ratio):
        return f"{self._home_display(ratio * 100, digits=2)} %" if ratio is not None else "—"

    @api.model
    def _home_format_mo(self, row):
        variation = row["actual_cost"] - row["standard_cost"]
        ratio = self._home_ratio(variation, row["standard_cost"])
        return dict(row, variation=variation, variation_pct=ratio, display={
            **{key: self._home_display(row[key]) for key in
               ("actual_trays", "actual_plants", "actual_cost", "standard_cost")},
            "variation": self._home_display(variation), "variation_pct": self._home_percent(ratio),
        })

    @api.model
    def get_home_operations(self, date_from=False, date_to=False, species_id=False):
        if (not self.env.company.step_nursery_company
                or not self.env.user.has_group("step_nursery_operations.group_nursery_operator")):
            raise AccessError(_("Se requiere acceso a Operación de vivero."))
        panel = self.with_context(allowed_company_ids=self.env.company.ids)
        first, last = panel._home_period(date_from, date_to)
        cycles, selected, species = panel._home_catalog(species_id)
        rows = panel._home_mo_rows(first, last, cycles, selected)
        total = panel._home_sum(rows, ("actual_trays", "actual_plants", "actual_cost", "standard_cost"))
        return {"date_from": fields.Date.to_string(first), "date_to": fields.Date.to_string(last),
                "species_options": species, "currency": panel.env.company.currency_id.name,
                "rows": [panel._home_format_mo(row) for row in rows],
                "missing_quantities": total["actual_plants"] is None or total["actual_trays"] is None,
                "total": panel._home_format_mo(total)}

    @api.model
    def _home_executive_tables(self, first, last, species_id=False):
        cycles, selected, species = self._home_catalog(species_id)
        company = self.env.company
        groups = {}
        def group(crop):
            key = crop.id or False
            if key not in groups:
                groups[key] = {"species_id": key, "species": crop.display_name or _("Sin especie"),
                               **dict.fromkeys(set(SALES_FIELDS + COST_FIELDS), 0.0)}
            return groups[key]

        programs = self.env["step.nursery.sales.program.line"].search([
            ("company_id", "=", company.id), ("state", "=", "current"), ("tray_qty", ">", 0),
            ("week_start", ">=", first), ("week_start", "<=", last),
        ])
        missing_budget = 0
        for line in programs:
            crop = self._home_species(line.species_id)
            if selected and crop != selected:
                continue
            row = group(crop)
            row["planned_sales"] += line.amount_company
            row["planned_plants"] += line.plant_qty
            row["planned_trays"] += line.tray_qty
            try:
                materials, stages = line._budget_values()
            except UserError:
                missing_budget += 1
                self._home_add(row, "planned_cost", None)
                continue
            if any(not cost for _, _, _, cost, _ in materials):
                missing_budget += 1
                self._home_add(row, "planned_cost", None)
            else:
                self._home_add(row, "planned_cost", sum(item[-1] for item in materials) + sum(item[-1] for item in stages))

        start, stop = self._utc_bounds(first, last)
        sales = self.env["sale.order.line"].search([
            ("company_id", "=", company.id), ("order_id.state", "=", "sale"),
            ("order_id.date_order", ">=", start), ("order_id.date_order", "<", stop),
            ("display_type", "=", False), ("is_downpayment", "=", False),
            ("order_id.step_nursery_generic_order", "=", False),
        ])
        invoices = self.env["account.move.line"].search([
            ("company_id", "=", company.id), ("move_id.state", "=", "posted"),
            ("move_id.move_type", "in", ["out_invoice", "out_refund"]),
            ("move_id.invoice_date", ">=", first), ("move_id.invoice_date", "<=", last),
            ("display_type", "=", "product"), ("product_id", "!=", False),
        ])
        related_sales = invoices.sale_line_ids
        plans = self.env["step.nursery.plan"].search([
            ("company_id", "=", company.id), ("sale_line_id", "in", (sales | related_sales).ids),
        ]).grouped("sale_line_id")
        def profile(line):
            source = self._home_line_cycles(line, plans, cycles)
            return self._home_product_profile(line.product_id, source)

        selected_sales = sales.browse()
        for line in sales:
            crop, factor = profile(line)
            if selected and crop != selected:
                continue
            selected_sales |= line
            row = group(crop)
            row["confirmed_sales"] += line.currency_id._convert(
                line.price_subtotal, company.currency_id, company,
                fields.Date.to_date(line.order_id.date_order), round=False)
            self._home_add(row, "confirmed_plants",
                           self._home_plant_qty(line.product_uom_qty, line.product_uom, factor))

        ambiguous_invoices = 0
        for item in invoices:
            related = item.sale_line_ids.filtered(lambda line: not line.is_downpayment and
                                                  not line.order_id.step_nursery_generic_order)
            if item.sale_line_ids and not related:
                continue
            profiles = {profile(line) for line in related if line.product_id == item.product_id}
            if not profiles:
                profiles = {self._home_product_profile(item.product_id, cycles.get(
                    item.product_id, self.env["step.nursery.cycle"]))}
            if len(profiles) == 1:
                crop, factor = profiles.pop()
            else:
                crop, factor = self.env["step.especie"], None
                ambiguous_invoices += 1
            if selected and crop != selected:
                continue
            row = group(crop)
            row["invoiced_sales"] -= item.balance
            sign = -1 if item.move_id.move_type == "out_refund" else 1
            self._home_add(row, "invoiced_plants",
                           self._home_plant_qty(sign * item.quantity, item.product_uom_id, factor))

        for mo in self._home_mo_rows(first, last, cycles, selected):
            row = group(self.env["step.especie"].browse(mo["species_id"] or []))
            for key in ("actual_trays", "actual_plants", "actual_cost"):
                self._home_add(row, key, mo[key])

        rows = sorted(groups.values(), key=lambda row: (not row["species_id"], row["species"]))
        totals = self._home_sum(rows, set(SALES_FIELDS + COST_FIELDS))
        def formatted(row):
            return dict(row, display={
                **{key: self._home_display(row[key], scale=1000) for key in SALES_FIELDS},
                **{key: self._home_display(row[key], scale=1000 if key.endswith("plants") else 1)
                   for key in ("planned_cost", "planned_trays", "actual_cost", "actual_trays", "actual_plants")},
                "confirmed_sales_pct": self._home_percent(self._home_ratio(row["confirmed_sales"], row["planned_sales"])),
                "confirmed_plants_pct": self._home_percent(self._home_ratio(row["confirmed_plants"], row["planned_plants"])),
                "planned_unit_cost": self._home_display(self._home_ratio(row["planned_cost"], row["planned_plants"]), 2),
                "actual_unit_cost": self._home_display(self._home_ratio(row["actual_cost"], row["actual_plants"]), 2),
            })

        def money(value):
            return format_amount(self.env, value, company.currency_id) if value is not None else "—"
        deviation = (self._home_ratio(totals["actual_cost"] - totals["planned_cost"], totals["planned_cost"])
                     if totals["planned_cost"] is not None else None)
        return {
            "species_options": species, "currency": company.currency_id.name,
            "rows": [formatted(row) for row in rows], "total": formatted(totals),
            "planned_sales": money(totals["planned_sales"]), "confirmed_sales": money(totals["confirmed_sales"]),
            "invoiced_sales": money(totals["invoiced_sales"]), "actual_cost": money(totals["actual_cost"]),
            "planned_cost": money(totals["planned_cost"]), "cost_deviation": self._home_percent(deviation),
            "missing_budget": missing_budget, "ambiguous_invoices": ambiguous_invoices,
            "missing_quantities": any(totals[key] is None for key in ("confirmed_plants", "invoiced_plants", "actual_plants", "actual_trays")),
            "unclassified": False in groups,
        }, selected_sales.ids
