from odoo import fields, models, tools


class MaintenanceReport(models.Model):
    _name = "step.maintenance.report"
    _description = "Informe por OT de mantenimiento"
    _auto = False
    _rec_name = "request_id"
    _order = "request_date desc, request_id, id"

    request_id = fields.Many2one("maintenance.request", string="OT", readonly=True)
    company_id = fields.Many2one("res.company", string="Compañía", readonly=True)
    currency_id = fields.Many2one("res.currency", readonly=True)
    request_date = fields.Date(string="Fecha OT", readonly=True)
    stage_id = fields.Many2one("maintenance.stage", string="Etapa", readonly=True)
    maintenance_type = fields.Selection(
        [("corrective", "Correctivo"), ("preventive", "Preventivo")],
        string="Tipo de mantenimiento", readonly=True,
    )
    equipment_id = fields.Many2one("maintenance.equipment", string="Equipo / maquinaria", readonly=True)
    employee_id = fields.Many2one("hr.employee", string="Trabajador", readonly=True)
    product_id = fields.Many2one("product.product", string="Producto", readonly=True)
    kind = fields.Selection(
        [("order", "OT"), ("labor", "Operarios"), ("expense", "Otros gastos"), ("spare", "Repuestos")],
        string="Concepto", readonly=True,
    )
    order_number = fields.Integer(string="Número de OT", aggregator="count_distinct", readonly=True)
    duration = fields.Float(string="Duración OT (horas)", readonly=True)
    labor_hours = fields.Float(string="Horas de operarios", readonly=True)
    labor_cost = fields.Monetary(string="Operarios", readonly=True)
    expense_cost = fields.Monetary(string="Otros gastos", readonly=True)
    spare_cost = fields.Monetary(string="Repuestos", readonly=True)
    total_cost = fields.Monetary(string="Total gasto OT", readonly=True)
    unvalued_moves = fields.Integer(string="Salidas de repuestos sin costo registrado", readonly=True)

    def init(self):
        tools.drop_view_if_exists(self.env.cr, self._table)
        self.env.cr.execute("""
            CREATE VIEW step_maintenance_report AS
            WITH entries AS (
                SELECT id::bigint * 4 AS id, id AS request_id, 'order' AS kind,
                       NULL::integer AS employee_id, NULL::integer AS product_id,
                       COALESCE(duration, 0) AS duration, 0.0 AS labor_hours,
                       0.0 AS labor_cost, 0.0 AS expense_cost, 0.0 AS spare_cost, 0 AS unvalued_moves
                  FROM maintenance_request
                UNION ALL
                SELECT id::bigint * 4 + 1, request_id, 'labor', employee_id, NULL,
                       0.0, hours, COALESCE(amount, 0), 0.0, 0.0, 0
                  FROM step_maintenance_labor
                UNION ALL
                SELECT id::bigint * 4 + 2, request_id, 'expense', NULL, product_id,
                       0.0, 0.0, 0.0, COALESCE(amount, 0), 0.0, 0
                  FROM step_maintenance_expense
                UNION ALL
                SELECT m.id::bigint * 4 + 3, p.mining_maintenance_request_id, 'spare', NULL, m.product_id,
                       0.0, 0.0, 0.0, 0.0, COALESCE(m.step_maintenance_value, 0),
                       CASE WHEN m.step_maintenance_value IS NULL THEN 1 ELSE 0 END
                  FROM stock_move m
                  JOIN stock_picking p ON p.id = m.picking_id
                 WHERE p.mining_maintenance_request_id IS NOT NULL AND m.state = 'done'
                   AND NOT COALESCE(m.scrapped, false) AND m.company_id = p.company_id
            )
            SELECT entries.*, r.id AS order_number, r.company_id, c.currency_id,
                   r.request_date, r.stage_id, r.maintenance_type, r.equipment_id,
                   entries.labor_cost + entries.expense_cost + entries.spare_cost AS total_cost
              FROM entries
              JOIN maintenance_request r ON r.id = entries.request_id
              JOIN res_company c ON c.id = r.company_id
        """)
