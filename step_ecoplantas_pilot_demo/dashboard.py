from odoo import _, api, models
from odoo.exceptions import AccessError, UserError


PILOT_DB = "ECOPLANTAS_PILOTO"
PILOT_DATA = "steps_nursery_pilot"
GREENHOUSE_GROUP = "step_ecoplantas_greenhouse.group_greenhouse"


class Http(models.AbstractModel):
    _inherit = "ir.http"

    def session_info(self):
        result = super().session_info()
        if self.env.cr.dbname == PILOT_DB:
            result["steps_ecoplantas_pilot_demo"] = True
            plan = self.env.ref(f"{PILOT_DATA}.plan_MRP10000", raise_if_not_found=False)
            if plan and self.env.user.has_group(GREENHOUSE_GROUP):
                company = plan.sudo().company_id
                if company in self.env.user.company_ids:
                    result["steps_greenhouse_company"] = company.id
        return result


class ResCompany(models.Model):
    _inherit = "res.company"

    @api.model
    def get_steps_greenhouse_dashboard(self):
        if self.env.cr.dbname != PILOT_DB:
            return super().get_steps_greenhouse_dashboard()
        if not self.env.user.has_group(GREENHOUSE_GROUP):
            raise AccessError(_("El panel requiere acceso a Invernadero."))
        plan = self.env.ref(f"{PILOT_DATA}.plan_MRP10000", raise_if_not_found=False)
        if not plan or plan.sudo().company_id != self.env.company:
            raise UserError(_("No hay un plan de siembra del piloto para la empresa activa."))
        plan.check_access("read")
        batch = plan.production_id
        plant = plan.product_id
        bom = plan.bom_id
        order = self.env.ref(f"{PILOT_DATA}.purchase_OC5001", raise_if_not_found=False)
        receipt = self.env["stock.picking"]
        if order and order.has_access("read") and order.company_id == self.env.company:
            receipt = order.picking_ids.filtered_domain([
                ("company_id", "=", self.env.company.id), ("state", "!=", "cancel"),
            ])[:1]
        point = self.env.ref(f"{PILOT_DATA}.quality_emergence_pt001", raise_if_not_found=False)
        if point and (not point.has_access("read") or point.company_id != self.env.company
                      or plant not in point.product_ids):
            point = None

        def card(record, state_field=None):
            if not record or not record.has_access("read"):
                return None
            status = None
            if state_field:
                choices = dict(record._fields[state_field]._description_selection(self.env))
                status = choices.get(record[state_field])
            return {"id": record.id, "model": record._name, "name": record.display_name, "status": status}

        return {
            "can_open_nursery": self.env.user.has_group("step_nursery_operations.group_nursery_operator"),
            "planned": plan.sowing_units,
            "operations": len(bom.operation_ids) if bom and bom.has_access("read") else None,
            "tasks": None,
            "subpage_metrics": {},
            "receipt": card(receipt, "state"),
            "batch": card(batch, "state"),
            "inspection": card(point),
            "dispatch": None,
            "project": None,
            "maintenance": None,
            "plant": card(plant) if self.env["stock.lot"].has_access("read") else None,
            "operational_links": [],
        }
