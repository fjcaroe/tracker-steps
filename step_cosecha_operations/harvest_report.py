"""Read-only worker and worksheet aggregates for native Harvest reports."""
from odoo import api, fields, models, tools
from odoo.tools import SQL


class HarvestOwnReportAmounts(models.Model):
    _inherit = 'step.cosecha.registry.line'

    harvest_report_deal = fields.Float(compute='_compute_harvest_report_costs', store=True)
    harvest_report_company_cost = fields.Float(compute='_compute_harvest_report_costs', store=True)

    @api.depends(
        'total_trato', 'cost_empresa', 'registry_id.state', 'contract_id.sueldo_base',
        'contract_id.resource_calendar_id.attendance_ids.hour_from',
        'contract_id.resource_calendar_id.attendance_ids.hour_to',
        'contract_id.resource_calendar_id.attendance_ids.dayofweek',
        'contract_id.resource_calendar_id.attendance_ids.day_period',
        'registry_id.company_id.sema_corrida_legal', 'registry_id.company_id.sema_corrida',
        'registry_id.company_id.gratificacion_legal', 'registry_id.company_id.gratifica',
        'registry_id.company_id.step_seguro', 'registry_id.company_id.step_feriado',
        'registry_id.company_id.step_ias',
    )
    def _compute_harvest_report_costs(self):
        for line in self:
            available = line.registry_id.state in ('costo', 'cont')
            line.harvest_report_deal = line.total_trato if available else 0
            line.harvest_report_company_cost = line.cost_empresa if available else 0


class HarvestContractorReportAmounts(models.Model):
    _inherit = 'step.cosecha.tarja.line'

    harvest_report_deal = fields.Float(compute='_compute_harvest_report_deal', store=True)

    @api.depends('trato_total', 'registry_id.state')
    def _compute_harvest_report_deal(self):
        for line in self:
            line.harvest_report_deal = (
                line.trato_total if line.registry_id.state in ('costo', 'cont') else 0
            )


class HarvestReport(models.Model):
    _name = 'step.harvest.report'
    _description = 'Informe de cosecha'
    _auto = False
    _rec_name = 'registry_id'
    _order = 'operation_day desc, id'

    registry_id = fields.Many2one('step.cosecha.registry', 'Orden de trabajo', readonly=True)
    company_id = fields.Many2one('res.company', 'Empresa', readonly=True)
    operation_day = fields.Date('Fecha', readonly=True)
    season_id = fields.Many2one('step.temporada', 'Temporada', readonly=True)
    harvest_type = fields.Selection(
        [('propio', 'Propia'), ('contratista', 'Contratista')], 'Tipo', readonly=True,
    )
    contractor_id = fields.Many2one('res.partner', 'Contratista', readonly=True)
    employee_id = fields.Many2one('hr.employee', 'Trabajador', readonly=True)
    cost_id = fields.Many2one('account.analytic.account', 'Centro de costos', readonly=True)
    plot_id = fields.Many2one('step.cuartel.line', 'Cuartel', readonly=True)
    species_id = fields.Many2one('step.especie', 'Especie', readonly=True)
    variety_id = fields.Many2one('step.variedad', 'Variedad', readonly=True)
    labor_id = fields.Many2one('product.template', 'Labor', readonly=True)
    harvest_pass = fields.Integer('Pasada', readonly=True, aggregator=None)
    boxes = fields.Float('Cajas', readonly=True)
    kilos = fields.Float('Kilos', readonly=True, digits='Product Unit of Measure')
    deal = fields.Float('Trato', readonly=True)
    company_cost = fields.Float('Costo empresa', readonly=True)
    bonus = fields.Float('Bonificación', readonly=True)
    total_cost = fields.Float('Costo total', readonly=True)
    hours = fields.Float('Horas', readonly=True)
    days = fields.Float('Jornadas', readonly=True)

    def init(self):
        kg = self.env.ref('uom.product_uom_kgm')
        units = self.env.ref('uom.product_uom_unit').category_id
        tools.drop_view_if_exists(self.env.cr, self._table)
        self.env.cr.execute(SQL("""
            CREATE VIEW %s AS
            WITH worksheet AS (
                SELECT id::bigint * 4 + 1 AS id, registry_id, employee_id, uom_id,
                       quantity, COALESCE(hrs, 0) + COALESCE(hrs_extra, 0) AS hours,
                       harvest_report_deal AS deal, harvest_report_company_cost AS company_cost,
                       0.0 AS bonus
                  FROM step_cosecha_registry_line
                 UNION ALL
                SELECT id::bigint * 4 + 2, registry_id, employee_id, uom_id, quantity,
                       hrs, harvest_report_deal, 0.0, harvest_bonus
                  FROM step_cosecha_tarja_line
            ), source AS (
                SELECT w.id, w.registry_id, w.employee_id, w.hours,
                       CASE WHEN r.state IN ('costo', 'cont') THEN w.deal END AS deal,
                       CASE WHEN r.state IN ('costo', 'cont') THEN w.company_cost END AS company_cost,
                       CASE WHEN r.state IN ('costo', 'cont') THEN w.bonus END AS bonus,
                       CASE WHEN u.category_id = %s THEN w.quantity ELSE 0 END AS worksheet_boxes,
                       CASE WHEN u.category_id = %s THEN w.quantity / u.factor * %s ELSE 0 END AS worksheet_kilos,
                       0.0 AS captured_boxes, 0.0 AS captured_kilos
                  FROM worksheet w
                  JOIN step_cosecha_registry r ON r.id = w.registry_id
                  LEFT JOIN uom_uom u ON u.id = COALESCE(w.uom_id, r.product_uom_id)
                 WHERE (MOD(w.id, 4) = 1 AND r.type_tarea = 'propio')
                    OR (MOD(w.id, 4) = 2 AND r.type_tarea = 'contratista')
                 UNION ALL
                SELECT id::bigint * 4 + 3, registry_id, employee_id, 0.0, NULL, NULL, NULL,
                       0.0, 0.0, qty_caja, qty_kg
                  FROM step_cosecha_tarja_registry_line
            ), worker AS (
                SELECT MIN(id) AS id, registry_id, employee_id, COALESCE(SUM(hours), 0) AS hours,
                       SUM(deal) AS deal, SUM(company_cost) AS company_cost, SUM(bonus) AS bonus,
                       COALESCE(SUM(worksheet_boxes), 0) AS worksheet_boxes,
                       COALESCE(SUM(worksheet_kilos), 0) AS worksheet_kilos,
                       COALESCE(SUM(captured_boxes), 0) AS captured_boxes,
                       COALESCE(SUM(captured_kilos), 0) AS captured_kilos
                  FROM source
                 GROUP BY registry_id, employee_id
            ), bases AS (
                SELECT worker.*,
                       CASE WHEN SUM(captured_boxes) OVER ot <> 0 THEN captured_boxes ELSE worksheet_boxes END AS box_basis,
                       CASE WHEN SUM(captured_kilos) OVER ot <> 0 THEN captured_kilos ELSE worksheet_kilos END AS known_kilos
                  FROM worker
                WINDOW ot AS (PARTITION BY registry_id)
            ), totals AS (
                SELECT bases.*, SUM(box_basis) OVER ot AS boxes_in_ot, SUM(known_kilos) OVER ot AS known_in_ot,
                       SUM(CASE WHEN known_kilos = 0 THEN GREATEST(box_basis, 0) ELSE 0 END) OVER ot AS boxes_without_weight
                  FROM bases
                WINDOW ot AS (PARTITION BY registry_id)
            ), assigned AS (
                SELECT t.id, t.registry_id, t.employee_id, t.hours, t.deal, t.company_cost, t.bonus,
                       CASE WHEN t.boxes_in_ot > 0 AND r.total_boxes > 0
                            THEN t.box_basis * r.total_boxes / t.boxes_in_ot ELSE t.box_basis END AS boxes,
                       CASE WHEN t.known_kilos <> 0 THEN t.known_kilos
                            WHEN t.boxes_without_weight > 0
                            THEN GREATEST(COALESCE(r.harvest_actual_kilos, 0) - t.known_in_ot, 0)
                                 * GREATEST(t.box_basis, 0) / t.boxes_without_weight
                            ELSE 0 END AS kilos
                  FROM totals t
                  JOIN step_cosecha_registry r ON r.id = t.registry_id
            ), assigned_totals AS (
                SELECT registry_id, SUM(boxes) AS boxes, SUM(kilos) AS kilos FROM assigned GROUP BY registry_id
            ), rows AS (
                SELECT * FROM assigned
                 UNION ALL
                SELECT r.id::bigint * 4, r.id, NULL, 0.0, NULL, NULL, NULL,
                       GREATEST(COALESCE(r.total_boxes, 0) - COALESCE(a.boxes, 0), 0),
                       GREATEST(COALESCE(r.harvest_actual_kilos, 0) - COALESCE(a.kilos, 0), 0)
                  FROM step_cosecha_registry r
                  LEFT JOIN assigned_totals a ON a.registry_id = r.id
                 WHERE a.registry_id IS NULL OR COALESCE(r.total_boxes, 0) - COALESCE(a.boxes, 0) > 0.000001
                    OR COALESCE(r.harvest_actual_kilos, 0) - COALESCE(a.kilos, 0) > 0.000001
            )
            SELECT rows.id, r.id AS registry_id, r.company_id, local_day.operation_day, season.id AS season_id,
                   r.type_tarea AS harvest_type, CASE WHEN r.type_tarea = 'contratista' THEN r.partner_id END AS contractor_id,
                   rows.employee_id, r.cost_id, r.cuartel_id AS plot_id,
                   COALESCE(rate.especie_id, variety.especie_id) AS species_id, r.variedad_id AS variety_id,
                   r.labor_id, r.qty_pasada AS harvest_pass, rows.boxes, rows.kilos,
                   rows.deal, rows.company_cost, rows.bonus,
                   CASE WHEN r.type_tarea = 'contratista' THEN rows.deal + rows.bonus
                        ELSE rows.company_cost END AS total_cost,
                   rows.hours, rows.hours / COALESCE(NULLIF(company.harvest_hours_per_day, 0), 8) AS days
              FROM rows
              JOIN step_cosecha_registry r ON r.id = rows.registry_id
              JOIN res_company company ON company.id = r.company_id
              LEFT JOIN product_pricelist rate ON rate.id = r.pricelist_id
              LEFT JOIN step_variedad variety ON variety.id = r.variedad_id
              CROSS JOIN LATERAL (
                  SELECT (r.date AT TIME ZONE 'UTC' AT TIME ZONE 'America/Santiago')::date AS operation_day
              ) local_day
              LEFT JOIN LATERAL (
                  SELECT s.id
                    FROM step_temporada s
                   WHERE (s.company_id IS NULL OR s.company_id = r.company_id)
                     AND local_day.operation_day BETWEEN s.start_date AND s.end_date
                   ORDER BY (s.company_id IS NOT NULL) DESC, s.start_date DESC, s.id
                   LIMIT 1
              ) season ON TRUE
        """, SQL.identifier(self._table), units.id, kg.category_id.id, kg.factor))
