from odoo import _, api, Command, fields, models
from odoo.exceptions import AccessError, UserError


class CountPlanner(models.TransientModel):
    _inherit = "step.stock.count.planner"

    category_id = fields.Many2one("product.category", string="Categoría de producto")
    product_id = fields.Many2one(required=False)
    product_ids = fields.Many2many("product.product", string="Productos", check_company=True)

    def _product_domain(self):
        self.ensure_one()
        domain = [
            ("active", "=", True), ("is_storable", "=", True),
            ("company_id", "in", [False, self.company_id.id]),
        ]
        if self.category_id:
            domain.append(("categ_id", "=", self.category_id.id))
        return domain

    @api.model
    def default_get(self, fields_list):
        values = super().default_get(fields_list)
        legacy = self.env.context.get("default_product_id")
        if legacy and "product_ids" in fields_list and not values.get("product_ids"):
            values["product_ids"] = [Command.set([legacy])]
        return values

    @api.onchange("category_id", "company_id")
    def _onchange_product_scope(self):
        self.product_ids = self.product_ids.filtered_domain(self._product_domain())

    def action_schedule(self):
        self.ensure_one()
        self.check_access("read")
        if not self.env.user.has_group("stock.group_stock_manager"):
            raise AccessError(_("Solo un responsable de Inventario puede programar el conteo."))
        if not self.company_id or self.company_id not in self.env.companies:
            raise AccessError(_("Seleccione una compañía habilitada para su usuario."))
        if self.location_id.usage != "internal" or self.location_id.company_id != self.company_id:
            raise UserError(_("Seleccione una ubicación interna de la compañía."))
        if not self.beginning or not self.ending or not 0 <= (self.ending - self.beginning).days <= 366:
            raise UserError(_("Indique un período válido de hasta un año."))

        selected = self.product_ids or self.product_id
        domain = self._product_domain()
        if selected:
            domain += [("id", "in", selected.ids)]
        elif not self.category_id:
            raise UserError(_("Seleccione una categoría o uno o más productos."))
        products = self.env["product.product"].with_company(self.company_id).search(domain)
        if selected and set(products.ids) != set(selected.ids):
            raise UserError(_("Seleccione productos almacenables de la categoría y compañía indicadas."))
        if not products:
            raise UserError(_("La categoría no contiene productos almacenables disponibles."))

        dates_by_product = {
            product: product.product_tmpl_id._step_count_effective_policy()._step_count_dates(self.beginning, self.ending)
            for product in products
        }
        missing_policy = [product.display_name for product, dates in dates_by_product.items() if not dates]
        if missing_policy:
            raise UserError(_("Los siguientes productos no tienen fechas en el período: %s")
                            % ", ".join(missing_policy[:10]))

        plan_model = self.env["step.stock.count.plan"]
        scope = {"company_id": self.company_id.id, "location_id": self.location_id.id}
        existing = plan_model.search([
            ("company_id", "=", scope["company_id"]), ("location_id", "=", scope["location_id"]),
            ("product_id", "in", products.ids), ("scheduled_date", ">=", self.beginning),
            ("scheduled_date", "<=", self.ending),
        ])
        wanted = {(product.id, day) for product, dates in dates_by_product.items() for day in dates}
        existing = existing.filtered(lambda plan: (plan.product_id.id, plan.scheduled_date) in wanted)
        occupied = {(plan.product_id.id, plan.scheduled_date) for plan in existing}
        plans = existing | plan_model.create([
            dict(scope, product_id=product.id, scheduled_date=day,
                 user_ids=[Command.set(self.user_ids.ids)],
                 name=_("Conteo de %(product)s en %(location)s",
                        product=product.display_name, location=self.location_id.display_name))
            for product, dates in dates_by_product.items() for day in dates if (product.id, day) not in occupied
        ])
        action = self.env["ir.actions.act_window"]._for_xml_id("step_stock_count_policy.action_count_plan")
        action.update(domain=[("id", "in", plans.ids)])
        return action
