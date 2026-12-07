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
