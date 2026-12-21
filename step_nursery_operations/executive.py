from collections import defaultdict

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.tools import float_compare, format_amount, formatLang


class NurseryExecutivePanel(models.TransientModel):
    _inherit = "step.nursery.operational.panel"

    @api.model
    def get_home_overview(self):
        result = super().get_home_overview()
        result["executive_allowed"] = (
            self.env.company.step_nursery_company and self.env.user.has_group("account.group_account_user")
        )
        return result

    @api.model
    def get_executive_overview(self, date_from=False, date_to=False, species_id=False):
        if (not self.env.company.step_nursery_company
                or not self.env.user.has_group("step_nursery_operations.group_nursery_operator")
                or not self.env.user.has_group("account.group_account_user")):
            raise AccessError(_("El resumen ejecutivo requiere acceso a Vivero y Contabilidad."))
        panel = self.with_context(allowed_company_ids=self.env.company.ids)
        first, last = panel._home_period(date_from, date_to)
        tables, selected_sales = panel._home_executive_tables(first, last, species_id)
        result = panel._executive_totals(first, last, sale_line_ids=selected_sales)
        result["tables"] = tables
        return result

    @api.model
    def _executive_totals(self, first, last, sale_line_ids=None):
        company = self.env.company
        currency = company.currency_id
        start, stop = self._utc_bounds(first, last)
        confirmed = [("company_id", "=", company.id), ("order_id.state", "=", "sale"),
                     ("order_id.date_order", ">=", start), ("order_id.date_order", "<", stop), ("display_type", "=", False),
                     ("is_downpayment", "=", False), ("order_id.step_nursery_generic_order", "=", False)]
        if sale_line_ids is not None:
            confirmed.append(("id", "in", sale_line_ids))
        lines = self.env["sale.order.line"].search(confirmed)
        plans = self.env["step.nursery.plan"].search([
            ("company_id", "=", company.id), ("order_id.state", "=", "sale"),
            ("sale_line_id", "in", lines.ids), ("order_id.date_order", ">=", start), ("order_id.date_order", "<", stop),
        ])
        # Include the native sales-linked MOs even if their sowing plan was never created.
        orders = self.env["mrp.production"].search([
            ("company_id", "=", company.id), ("state", "!=", "cancel"),
            ("step_is_nursery_manufacturing", "=", True), "|", "|",
            ("sale_line_id", "in", lines.ids), ("move_dest_ids.sale_line_id", "in", lines.ids),
            ("step_nursery_plan_ids", "in", plans.ids),
        ])
        groups = defaultdict(lambda: {"sales": 0.0, "invoiced": 0.0, "budget": 0.0, "actual": 0.0,
                                      "unplanned": 0, "lines": 0})
        orders_by_line = defaultdict(lambda: self.env["mrp.production"])
        ambiguous = 0
        ambiguous_lines = self.env["sale.order.line"]
        for order in orders:
            related = order.sale_line_id | order.move_dest_ids.sale_line_id | order.step_nursery_plan_ids.sale_line_id
            if len(related) == 1 and related in lines:
                orders_by_line[related.id] |= order
            elif related & lines:
                ambiguous += 1
                ambiguous_lines |= related & lines
        generic_costs = {}
        for line in lines:
            row = groups[line.product_id]
            row["lines"] += 1
            row["sales"] += line.currency_id._convert(line.price_subtotal, currency, company,
                                                       fields.Date.to_date(line.order_id.date_order), round=False)
            mos = orders_by_line[line.id]
            covered = bool(mos) or float_compare(line.step_nursery_generic_allocated_qty, line.product_uom_qty,
                                                 precision_rounding=line.product_uom.rounding) >= 0
            allocations = line.move_ids.filtered(lambda move: move.state != "cancel" and not move.origin_returned_move_id
                                                 and move.location_dest_id.usage == "customer").move_line_ids.filtered("step_nursery_generic_production_id")
            for source, items in allocations.grouped("step_nursery_generic_production_id").items():
                if source.id not in generic_costs:
                    try:
                        generic_costs[source.id] = source._step_nursery_cost_values()
                    except UserError:
                        generic_costs[source.id] = False
                cost = generic_costs[source.id]
                if not cost:
                    covered = False
                    continue
                unit = self.env.ref("uom.product_uom_unit")
                quantity = sum(item.product_uom_id._compute_quantity(item.quantity, unit, round=False) for item in items)
                row["actual"] += quantity * cost["unit_cost"]
                row["budget"] += quantity * source.step_nursery_standard_total / cost["useful"]
            if not covered or line in ambiguous_lines:
                row["unplanned"] += 1
            if not mos:
                continue
            # Reconcile with the same native movements and workorder costs as Forecast.
            moves = mos.move_raw_ids.filtered(lambda move: move.state != "cancel")
            work = mos.workorder_ids.filtered(lambda item: item.state != "cancel")
            row["budget"] += sum(moves.mapped("step_nursery_standard_component_total"))
            row["budget"] += sum(work.mapped("step_nursery_standard_stage_total"))
            row["actual"] -= sum(moves.filtered(lambda move: move.state == "done").stock_valuation_layer_ids.mapped("value"))
            row["actual"] += sum(item._cal_cost() for item in work if item.state == "done")
        excluded_invoices = 0
        for invoice_line in lines.invoice_lines.filtered(
            lambda item: item.move_id.state == "posted" and item.move_id.move_type in ("out_invoice", "out_refund")
        ):
            related = invoice_line.sale_line_ids
            products = related.product_id
            if len(products) != 1 or related - lines:
                excluded_invoices += 1
                continue
            groups[products]["invoiced"] -= invoice_line.balance
        totals = {key: sum(row[key] for row in groups.values()) for key in (
            "sales", "invoiced", "budget", "actual", "unplanned", "lines"
        )}
        def money(value):
            return format_amount(self.env, value, currency) if value is not None else "—"
        def percent(value):
            return f"{formatLang(self.env, value * 100, digits=1)} %" if value is not None else "—"
        complete = not totals["unplanned"] and not ambiguous
        margin = totals["sales"] - totals["budget"] if complete else None
        actual_margin = totals["invoiced"] - totals["actual"] if complete and not excluded_invoices else None
        rankings = []
        for product, row in groups.items():
            projected = row["sales"] - row["budget"] if not row["unplanned"] else None
            rankings.append({"product": product.display_name, "product_id": product.id,
                             "sales": row["sales"], "sales_display": money(row["sales"]),
                             "margin": projected, "margin_display": money(projected),
                             "margin_pct": percent(projected / row["sales"] if projected is not None and row["sales"] else None)})
        rankings_by_sales = sorted(rankings, key=lambda row: (-row["sales"], row["product"]))[:5]
        rankings_by_margin = sorted((row for row in rankings if row["margin"] is not None),
                                     key=lambda row: (-row["margin"], row["product"]))[:5]
        return {
            "date_from": fields.Date.to_string(first), "date_to": fields.Date.to_string(last),
            "sales": money(totals["sales"]), "invoiced": money(totals["invoiced"]),
            "cost": money(totals["actual"]), "budget": money(totals["budget"]),
            "cost_deviation": percent((totals["actual"] - totals["budget"]) / totals["budget"]
                                      if complete and totals["budget"] else None),
            "margin": money(margin), "margin_pct": percent(margin / totals["sales"]
                                                           if margin is not None and totals["sales"] else None),
            "actual_margin": money(actual_margin), "unplanned": totals["unplanned"],
            "ambiguous": ambiguous, "excluded_invoices": excluded_invoices, "lines": totals["lines"],
            "sales_ranking": rankings_by_sales, "margin_ranking": rankings_by_margin,
            "amounts": {**totals, "margin": margin, "actual_margin": actual_margin},
        }
