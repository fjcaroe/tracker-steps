import math

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError


class PpeGroup(models.Model):
    _name = "step.ppe.group"
    _description = "Grupo EPP"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "sequence, name, id"

    name = fields.Char(required=True, translate=True)
    active = fields.Boolean(default=True)
    sequence = fields.Integer(default=10)
    protection = fields.Char(string="Qué protege")


class ProductTemplate(models.Model):
    _inherit = "product.template"

    step_ppe_group_id = fields.Many2one("step.ppe.group", string="Grupo EPP", ondelete="restrict")
    step_ppe_protection = fields.Char(string="Qué protege", compute="_compute_step_ppe_protection")
    step_mining_task = fields.Boolean(string="Tarea de minería")
    step_task_ppe_line_ids = fields.One2many("step.task.ppe.line", "task_id", string="EPP de la labor", copy=False)

    @api.depends("step_ppe_group_id.protection", "step_proteje")
    def _compute_step_ppe_protection(self):
        for product in self:
            group = product.step_ppe_group_id
            product.step_ppe_protection = group.protection if group else product.step_proteje

    def write(self, vals):
        if vals.get("step_epp") is False and self.filtered("step_epp"):
            domain = [("product_id.product_tmpl_id", "in", self.ids)]
            if any(self.env[model].sudo().search_count(domain, limit=1)
                   for model in ("step.job.ppe.line", "step.task.ppe.line")):
                raise ValidationError(_("Retire el producto de las fichas de EPP antes de desmarcarlo."))
        if vals.get("step_mining_task") is False and self.filtered("step_task_ppe_line_ids"):
            raise ValidationError(_("Retire los EPP de la labor antes de desmarcar Tarea de minería."))
        result = super().write(vals)
        if "company_id" in vals:
            for model in ("step.job.ppe.line", "step.task.ppe.line"):
                lines = self.env[model].sudo().search([("product_id.product_tmpl_id", "in", self.ids)])
                lines._check_company(["product_id"])
            self.sudo().step_task_ppe_line_ids._check_company(["product_id"])
        return result


class HrJob(models.Model):
    _inherit = "hr.job"

    step_job_ppe_line_ids = fields.One2many("step.job.ppe.line", "job_id", string="EPP del cargo", copy=False)

    def write(self, vals):
        result = super().write(vals)
        if "company_id" in vals:
            self.sudo().step_job_ppe_line_ids._check_company(["product_id"])
        return result


class PpeRequirement(models.AbstractModel):
    _name = "step.ppe.requirement"
    _description = "Requisito de EPP"
    _check_company_auto = True

    company_id = fields.Many2one("res.company")
    product_id = fields.Many2one(
        "product.product", string="Producto", required=True, ondelete="restrict", check_company=True,
    )
    uom_id = fields.Many2one(related="product_id.uom_id", string="UdM")
    quantity = fields.Float(string="Cantidad", required=True, default=1, digits="Product Unit of Measure")
    protection = fields.Char(related="product_id.step_ppe_protection", string="Qué protege")

    @api.constrains("product_id", "quantity")
    def _check_requirement(self):
        for line in self:
            if not line.product_id.step_epp:
                raise ValidationError(_("Seleccione un producto marcado como EPP."))
            if not math.isfinite(line.quantity) or line.quantity <= 0:
                raise ValidationError(_("La cantidad de EPP debe ser mayor que cero."))


class JobPpeLine(models.Model):
    _name = "step.job.ppe.line"
    _inherit = "step.ppe.requirement"
    _description = "EPP del cargo"
    _sql_constraints = [
        ("job_product_unique", "unique(job_id, product_id)", "El producto ya está asignado a este cargo."),
    ]

    job_id = fields.Many2one("hr.job", required=True, ondelete="cascade", index=True)
    company_id = fields.Many2one(related="job_id.company_id", store=True, index=True)


class TaskPpeLine(models.Model):
    _name = "step.task.ppe.line"
    _inherit = "step.ppe.requirement"
    _description = "EPP de la labor minera"
    _sql_constraints = [
        ("task_product_unique", "unique(task_id, product_id)", "El producto ya está asignado a esta labor."),
    ]

    task_id = fields.Many2one("product.template", required=True, ondelete="cascade", index=True)
    company_id = fields.Many2one(related="task_id.company_id", store=True, index=True)

    @api.constrains("task_id")
    def _check_mining_task(self):
        if any(not line.task_id.step_mining_task for line in self):
            raise ValidationError(_("Marque el producto como Tarea de minería antes de definir su EPP."))
