from odoo import fields, models
from odoo.tools import SQL


_PLAN_COLUMNS = SQL("""
    plan.id AS plan_id, plan.company_id, sale.partner_id, cycle.species_id,
    plan.promised_at, plan.tray_count, plan.promised_units
""")
_PLAN_SOURCE = SQL("""
    FROM step_nursery_plan plan
    JOIN sale_order_line line ON line.id = plan.sale_line_id
    JOIN sale_order sale ON sale.id = line.order_id
    JOIN step_nursery_cycle cycle ON cycle.id = plan.cycle_id
""")


class NurseryPlanningReport(models.AbstractModel):
    _name = "step.nursery.planning.report"
    _description = "Datos de informes de planes de siembra"
    _rec_name = "plan_id"

    plan_id = fields.Many2one("step.nursery.plan", string="Plan de siembra", readonly=True)
    company_id = fields.Many2one("res.company", string="Empresa", readonly=True)
    partner_id = fields.Many2one("res.partner", string="Cliente", readonly=True)
    species_id = fields.Many2one("step.especie", string="Especie", readonly=True)
    promised_at = fields.Datetime(string="Entrega comprometida", readonly=True)

    def action_open_plan(self):
        self.ensure_one()
        self.check_access("read")
        self.plan_id.check_access("read")
        return {
            "type": "ir.actions.act_window",
            "res_model": self.plan_id._name,
            "res_id": self.plan_id.id,
            "view_mode": "form",
            "views": [(False, "form")],
        }


class NurseryPlanReport(models.Model):
    _name = "step.nursery.plan.report"
    _inherit = "step.nursery.planning.report"
    _description = "Informe de planes de siembra"
    _auto = False
    _log_access = False
    _order = "promised_at, id"

    sowing_at = fields.Datetime(string="Siembra calculada", readonly=True)
    tray_count = fields.Integer(string="Bandejas", readonly=True)
    promised_units = fields.Integer(string="Plantas del pedido", readonly=True)

    def init(self):
        self.env.cr.execute(SQL("""
            CREATE OR REPLACE VIEW step_nursery_plan_report AS
            SELECT plan.id, %s, plan.sowing_at
            %s
            WHERE sale.state != 'cancel'
        """, _PLAN_COLUMNS, _PLAN_SOURCE))


class NurseryPlanStageReport(models.Model):
    _name = "step.nursery.plan.stage.report"
    _inherit = "step.nursery.planning.report"
    _description = "Planes de siembra por etapa"
    _auto = False
    _log_access = False
    _order = "start_date, operation_id, id"

    operation_id = fields.Many2one("mrp.routing.workcenter", string="Etapa", readonly=True)
    start_date = fields.Date(string="Inicio de etapa", readonly=True)
    end_date = fields.Date(string="Fin de etapa", readonly=True)
    tray_count = fields.Integer(string="Bandejas por etapa", readonly=True)
    promised_units = fields.Integer(string="Plantas del pedido por etapa", readonly=True)

    def init(self):
        self.env.cr.execute(SQL("""
            CREATE OR REPLACE VIEW step_nursery_plan_stage_report AS
            SELECT stage.id, %s, stage.operation_id, stage.start_date, stage.end_date
            %s
            JOIN step_nursery_plan_stage stage ON stage.plan_id = plan.id
            WHERE sale.state != 'cancel'
        """, _PLAN_COLUMNS, _PLAN_SOURCE))
