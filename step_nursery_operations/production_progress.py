from odoo import api, fields, models


class NurseryProductionProgress(models.Model):
    _inherit = "mrp.production"

    step_nursery_current_workorder_id = fields.Many2one(
        "mrp.workorder", string="Etapa actual", compute="_compute_nursery_progress")
    step_nursery_workorders_done = fields.Integer(string="Etapas completadas", compute="_compute_nursery_progress")
    step_nursery_workorders_total = fields.Integer(string="Total etapas", compute="_compute_nursery_progress")
    step_nursery_progress_pct = fields.Float(string="Avance de etapas (%)", compute="_compute_nursery_progress")
    step_nursery_stage_days_elapsed = fields.Integer(
        string="Días en etapa actual", compute="_compute_nursery_progress")
    step_nursery_stage_end = fields.Date(string="Término previsto de etapa", compute="_compute_nursery_progress")
    step_nursery_days_remaining = fields.Integer(string="Días hasta término de etapa", compute="_compute_nursery_progress")
    step_nursery_stage_delay = fields.Integer(string="Días de atraso de etapa", compute="_compute_nursery_progress")
    step_nursery_delivery_date = fields.Date(string="Entrega comprometida", compute="_compute_nursery_progress")
    step_nursery_progress_partner_ids = fields.Many2many(
        "res.partner", string="Clientes", compute="_compute_nursery_progress")
    step_nursery_progress_location_ids = fields.Many2many(
        "stock.location", string="Ubicación planificada hoy", compute="_compute_nursery_progress")

    @api.depends_context("tz")
    @api.depends("state", "date_deadline", "sale_line_id.order_id.partner_id",
                 "workorder_ids.state", "workorder_ids.date_start", "workorder_ids.date_finished",
                 "workorder_ids.operation_id", "workorder_ids.operation_id.sequence",
                 "step_nursery_plan_ids.partner_id", "step_nursery_plan_ids.promised_at",
                 "step_nursery_plan_ids.stage_ids.operation_id", "step_nursery_plan_ids.stage_ids.end_date",
                 "step_nursery_plan_ids.slot_ids.start_date", "step_nursery_plan_ids.slot_ids.end_date",
                 "step_nursery_plan_ids.slot_ids.location_id", "step_nursery_plan_ids.slot_ids.bench_id")
    def _compute_nursery_progress(self):
        today = fields.Date.context_today(self)
        for production in self:
            stages = production.workorder_ids.filtered(lambda work: work.state != "cancel").sorted(
                key=lambda work: (work.operation_id.sequence, work.id))
            completed = stages.filtered(lambda work: work.state == "done")
            active = stages.filtered(lambda work: work.state == "progress")
            pending = stages - completed
            current = (active or pending)[:1] if production.state not in ("done", "cancel") else stages.browse()
            plans = production.step_nursery_plan_ids
            planned_end = plans.stage_ids.filtered(lambda stage: stage.operation_id == current.operation_id).mapped("end_date") if current else []
            stage_end = max(planned_end, default=False)
            if current and not stage_end and current.date_finished:
                stage_end = fields.Date.context_today(production, current.date_finished)
            elapsed = 0
            if current and current.state == "progress" and current.date_start:
                elapsed = max(0, (today - fields.Date.context_today(production, current.date_start)).days)
            remaining = (stage_end - today).days if stage_end else 0
            dates = [fields.Date.context_today(production, day) for day in plans.mapped("promised_at") if day]
            if not dates and production.date_deadline:
                dates = [fields.Date.context_today(production, production.date_deadline)]
            slots = plans.slot_ids.filtered(lambda slot: slot.start_date <= today <= slot.end_date)
            locations = slots.bench_id | slots.filtered(lambda slot: not slot.bench_id).location_id
            production.step_nursery_current_workorder_id = current
            production.step_nursery_workorders_done = len(completed)
            production.step_nursery_workorders_total = len(stages)
            production.step_nursery_progress_pct = 100 * len(completed) / len(stages) if stages else 0
            production.step_nursery_stage_days_elapsed = elapsed
            production.step_nursery_stage_end = stage_end
            production.step_nursery_days_remaining = max(0, remaining)
            production.step_nursery_stage_delay = max(0, -remaining)
            production.step_nursery_delivery_date = min(dates, default=False)
            production.step_nursery_progress_partner_ids = plans.partner_id | production.sale_line_id.order_id.partner_id
            production.step_nursery_progress_location_ids = locations
