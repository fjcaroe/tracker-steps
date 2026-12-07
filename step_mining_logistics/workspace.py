from odoo import _, api, models
from odoo.exceptions import AccessError


class MiningWorkspace(models.AbstractModel):
    _name = "step.mining.workspace"
    _description = "Inicio de operación minera"

    @api.model
    def load_overview(self):
        if not self.env.user.has_group("base.group_user"):
            raise AccessError(_("Se requiere acceso interno para consultar Minería."))
        company_domain = [("company_id", "in", self.env.companies.ids)]
        metrics = []
        if self.env.user.has_group("purchase.group_purchase_user"):
            metrics.append(self._metric(
                "purchase", _("Compras por confirmar"), "purchase.order",
                company_domain + [("state", "in", ["draft", "sent", "to approve"])],
            ))
        if self.env.user.has_group("stock.group_stock_user"):
            open_pickings = company_domain + [("state", "not in", ["done", "cancel"])]
            metrics.append(self._metric(
                "receipts", _("Recepciones pendientes"), "stock.picking",
                open_pickings + [("picking_type_code", "=", "incoming"), ("mining_quarantine_receipt", "=", False)],
            ))
            metrics.append(self._metric(
                "dispatch", _("Salidas al taller pendientes"), "stock.picking",
                open_pickings + [("mining_maintenance_dispatch", "=", True)],
            ))
            locations = self.env["stock.picking.type"].search(company_domain + [
                ("mining_quarantine_receipt", "=", True),
            ]).default_location_dest_id
            domain = company_domain + [("location_id", "child_of", locations.ids), ("quantity", ">", 0)]
            products = self.env["stock.quant"]._read_group(domain, ["product_id"]) if locations else []
            metrics.append(self._metric(
                "quarantine", _("Productos en cuarentena"), "stock.quant", domain, count=len(products),
            ))
        metrics.append(self._metric(
            "maintenance", _("Solicitudes de mantención abiertas"), "maintenance.request",
            company_domain + [("archive", "=", False), ("done", "=", False)],
        ))

        demo = []
        for code, name in (
            ("purchase", _("Compra de filtros")),
            ("quarantine", _("Recepción en cuarentena")),
            ("request", _("Solicitud del equipo DEMO-01")),
            ("dispatch", _("Despacho al taller")),
        ):
            record = self.env.ref(f"steps_mining_demo.{code}", raise_if_not_found=False)
            if record and record.has_access("read") and record.company_id in self.env.companies:
                demo.append({
                    "key": code, "label": name, "action": {
                        "type": "ir.actions.act_window", "name": name, "res_model": record._name,
                        "res_id": record.id, "views": [(False, "form")],
                    },
                })
        return {"metrics": metrics, "demo": demo}

    @api.model
    def _metric(self, key, name, model, domain, count=None):
        if count is None:
            count = self.env[model].search_count(domain)
        return {
            "key": key, "label": name, "count": count,
            "action": {
                "type": "ir.actions.act_window", "name": name, "res_model": model,
                "domain": domain, "views": [(False, "list"), (False, "form")],
                "context": {"create": False, "edit": False, "delete": False},
            },
        }

    @api.model
    def load_site_map(self):
        if not self.env.user.has_group("stock.group_stock_user"):
            raise AccessError(_("Se requiere acceso a Inventario para consultar el plano."))
        operations = self.env["stock.picking.type"]
        dispatch = operations.search([
            ("company_id", "=", self.env.company.id), ("mining_maintenance_dispatch", "=", True),
        ], order="id", limit=1)
        warehouse = dispatch.warehouse_id
        if not warehouse:
            return {"warehouse": "", "zones": []}
        quarantine = operations.search([
            ("warehouse_id", "=", warehouse.id), ("mining_quarantine_receipt", "=", True),
        ], order="id", limit=1)
        company = [("company_id", "=", warehouse.company_id.id)]
        zones = []
        for key, title, location, operation in (
            ("receiving", _("Recepción"), warehouse.in_type_id.default_location_dest_id, warehouse.in_type_id),
            ("warehouse", _("Bodega"), warehouse.lot_stock_id, False),
            ("quarantine", _("Cuarentena"), quarantine.default_location_dest_id, False),
            ("workshop", _("Taller"), dispatch.default_location_dest_id, dispatch),
        ):
            if not location:
                continue
            if operation:
                model = "stock.picking"
                domain = company + [("picking_type_id", "=", operation.id), ("state", "not in", ("done", "cancel"))]
                subtitle = _("Traslados abiertos")
            else:
                model = "stock.quant"
                domain = company + [("location_id", "child_of", location.id), ("quantity", ">", 0)]
                subtitle = _("Líneas de existencias")
            zones.append({
                **self._metric(key, title, model, domain),
                "location": location.display_name, "subtitle": subtitle,
            })
        return {"warehouse": warehouse.display_name, "zones": zones}
