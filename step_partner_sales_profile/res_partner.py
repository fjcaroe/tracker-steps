from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import AccessError
from odoo.tools import format_amount, format_date, formatLang


class ResPartner(models.Model):
    _inherit = "res.partner"

    step_top_sale_products = fields.Html(
        string="Productos más comprados",
        compute="_compute_step_top_sale_products",
        groups="sales_team.group_sale_salesman",
    )

    def action_step_mark_customer(self):
        self.ensure_one()
        if not self.env.user.has_group("sales_team.group_sale_salesman"):
            raise AccessError(_("Se requiere acceso a Ventas para marcar un cliente."))
        self.check_access("write")
        if not self.customer_rank:
            self.customer_rank = 1
        return True

    def action_step_mark_supplier(self):
        self.ensure_one()
        if not self.env.user.has_group("purchase.group_purchase_user"):
            raise AccessError(_("Se requiere acceso a Compras para marcar un proveedor."))
        self.check_access("write")
        if not self.supplier_rank:
            self.supplier_rank = 1
        return True

    @api.depends("commercial_partner_id")
    @api.depends_context("company", "lang", "tz", "uid")
    def _compute_step_top_sale_products(self):
        report = self.env["sale.report"]
        company = self.env.company
        for partner in self:
            if not partner.commercial_partner_id:
                partner.step_top_sale_products = False
                continue
            rows = report._read_group(
                [
                    ("commercial_partner_id", "=", partner.commercial_partner_id.id),
                    ("company_id", "=", company.id),
                    ("state", "in", report._get_done_states()),
                    ("product_id", "!=", False),
                ],
                ["product_id"],
                ["product_uom_qty:sum", "price_subtotal:sum", "date:max"],
                order="price_subtotal:sum DESC, product_id",
                limit=5,
            )
            partner.step_top_sale_products = partner._step_format_sale_products(rows, company)

    def _step_format_sale_products(self, rows, company):
        if not rows:
            return Markup("<p>%s</p>") % _("Sin ventas confirmadas visibles en la compañía activa.")
        cells = Markup().join(
            Markup("<tr><td>%s</td><td>%s %s</td><td>%s</td><td>%s</td></tr>") % (
                product.display_name,
                formatLang(self.env, quantity, dp="Product Unit of Measure"),
                product.uom_id.name,
                format_amount(self.env, amount, company.currency_id),
                format_date(self.env, fields.Datetime.context_timestamp(self, last_order).date()),
            )
            for product, quantity, amount, last_order in rows
        )
        return Markup(
            '<table class="table table-sm">'
            '<caption>%s</caption><thead><tr><th scope="col">%s</th><th scope="col">%s</th>'
            '<th scope="col">%s</th><th scope="col">%s</th></tr></thead><tbody>%s</tbody></table>'
        ) % (
            _("Ventas confirmadas de la compañía activa, ordenadas por monto sin impuestos."),
            _("Producto"), _("Cantidad"), _("Monto"), _("Fecha última compra"), cells,
        )
