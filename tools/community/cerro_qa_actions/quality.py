"""QA pass/fail checks over existing picking, point, inspection and alert rows."""
from markupsafe import escape
from odoo import _, fields, models
from odoo.exceptions import UserError
from odoo.addons.step_cerro_pack_reports.models import HistoricalRecord
from odoo.addons.step_cerro_receipt_form.models import ReceiptArchive

from .common import form, guard, lock, scoped, trusted, ensure_qa
from .policy import quality_complete

QUALITY = 'quality.group_quality_user'


class Team(HistoricalRecord, models.Model):
    _name = 'quality.alert.team'
    _description = 'Equipo de Calidad'
    _auto = False
    _log_access = True
    name = fields.Char(readonly=True)
    company_id = fields.Many2one('res.company', readonly=True)

    def _check_removed_columns(self, log=False):
        return None


class TestType(HistoricalRecord, models.Model):
    _name = 'quality.point.test_type'
    _description = 'Tipo de control de Calidad'
    _auto = False
    _log_access = True
    technical_name = fields.Char(readonly=True)
    _rec_name = 'technical_name'

    def _check_removed_columns(self, log=False):
        return None


class Check(ReceiptArchive, models.Model):
    _inherit = 'quality.check'
    team_id = fields.Many2one('quality.alert.team', readonly=True)
    test_type_id = fields.Many2one('quality.point.test_type', readonly=True)
    measure_on = fields.Selection([('operation', 'Operación'), ('product', 'Producto'),
                                   ('move_line', 'Línea')], readonly=True)
    user_id = fields.Many2one('res.users', readonly=True)
    control_date = fields.Datetime(readonly=True)
    additional_note = fields.Text(readonly=True)

    def _allows_receipt_stock(self):
        return trusted(self)


class Alert(ReceiptArchive, models.Model):
    _inherit = 'quality.alert'
    team_id = fields.Many2one('quality.alert.team', readonly=True)
    check_id = fields.Many2one('quality.check', readonly=True)
    user_id = fields.Many2one('res.users', readonly=True)
    description = fields.Html(readonly=True, sanitize=True)

    def _allows_receipt_stock(self):
        return trusted(self)


class Picking(models.Model):
    _inherit = 'stock.picking'

    def _qa_points(self):
        # Restrict this adapter to unconditional pass/fail checks per operation.
        self.env.cr.execute("""
            SELECT p.id,p.team_id,p.test_type_id,t.technical_name,p.measure_on,
                   p.measure_frequency_type,team.company_id
              FROM quality_point p
              JOIN quality_point_stock_picking_type_rel r ON r.quality_point_id=p.id
              LEFT JOIN quality_point_test_type t ON t.id=p.test_type_id AND t.active
              LEFT JOIN quality_alert_team team ON team.id=p.team_id
             WHERE r.stock_picking_type_id=%s AND p.active AND (p.company_id IS NULL OR p.company_id=%s)
             ORDER BY p.sequence,p.id
        """, [self.picking_type_id.id, self.company_id.id])
        rows = self.env.cr.fetchall()
        for point, team, kind, test, measure, frequency, company in rows:
            if (not team or not kind or test != 'passfail' or measure != 'operation'
                    or frequency != 'all' or company not in (None, self.company_id.id)):
                raise UserError(_('El plan requiere un tipo de inspección no habilitado en este piloto.'))
        if rows:
            self.env.cr.execute("""
                SELECT 1 FROM product_product_quality_point_rel WHERE quality_point_id=ANY(%s)
                UNION ALL SELECT 1 FROM product_category_quality_point_rel WHERE quality_point_id=ANY(%s)
            """, [[row[0] for row in rows]] * 2)
            if self.env.cr.fetchone():
                raise UserError(_('Este plan requiere inspección específica de producto.'))
        return {row[0]: (row[1], row[2]) for row in rows}

    def _cerro_checked_quality(self):
        ensure_qa(self.env)
        for record in self:
            lock(record)
            required = record._qa_points()
            record.env.cr.execute("""
                SELECT c.point_id,c.quality_state,c.company_id,t.technical_name,c.measure_on
                FROM quality_check c LEFT JOIN quality_point_test_type t ON t.id=c.test_type_id
                WHERE c.picking_id=%s FOR UPDATE OF c""", [record.id])
            results = record.env.cr.fetchall()
            if not results and not required:
                continue
            if any(company != record.company_id.id or kind != 'passfail' or measure != 'operation'
                   for _, _, company, kind, measure in results):
                return False
            if not quality_complete(required, [(key, state) for key, state, *_ in results]):
                return False
        return True

    def button_validate(self):
        # The original receipt provider checks configured plans on fruit.
        # Other transfers also need to respect inspections entered in QA.
        others = self.filtered(lambda p: not p.step_fruit_reception_kind and p.state not in ('done', 'cancel'))
        if others:
            others.check_access('write')
            self.env.cr.execute('SELECT DISTINCT picking_id FROM quality_check WHERE picking_id=ANY(%s)',
                                [others.ids])
            checked = self.browse(sorted(row[0] for row in self.env.cr.fetchall()))
            if checked and not checked._cerro_checked_quality():
                raise UserError(_('Hay controles pendientes o rechazados en la transferencia.'))
        return super().button_validate()

    def _qa_quality_list(self, model, title, view):
        guard(self, group=QUALITY)
        self.env[model].check_access('read')
        return {'type': 'ir.actions.act_window', 'name': title, 'res_model': model,
                'views': [(self.env.ref('step_cerro_qa_actions.' + view).id, 'list')],
                'domain': [('picking_id', '=', self.id), ('company_id', '=', self.company_id.id)],
                'context': {'create': False, 'edit': False, 'delete': False}}

    def action_open_quality_check_picking(self):
        return self._qa_quality_list('quality.check', _('Inspecciones'), 'check_list')

    def open_quality_alert_picking(self):
        return self._qa_quality_list('quality.alert', _('Alertas de calidad'), 'alert_list')

    def _qa_pending(self):
        self.ensure_one()
        if self.state in ('cancel', 'done'):
            raise UserError(_('La transferencia ya está cerrada.'))
        required = self._qa_points()
        checks = self.check_ids
        if any(c.company_id != self.company_id for c in checks):
            raise UserError(_('La compañía del control no coincide con la transferencia.'))
        pending = checks.filtered(lambda c: c.quality_state == 'none')[:1]
        if pending:
            self.env.cr.execute("""SELECT 1 FROM quality_check c JOIN quality_point_test_type t
                ON t.id=c.test_type_id WHERE c.id=%s AND c.measure_on='operation'
                AND t.technical_name='passfail' AND t.active""", [pending.id])
            if not self.env.cr.fetchone():
                raise UserError(_('Este control requiere otro instrumento de medición.'))
            return pending, pending.point_id.id, pending.team_id.id, pending.test_type_id.id
        for point_id, (team, kind) in required.items():
            if point_id not in checks.point_id.ids:
                return pending, point_id, team, kind
        self.env.cr.execute("SELECT 1 FROM quality_check WHERE picking_id=%s LIMIT 1", [self.id])
        if checks or self.env.cr.fetchone():
            raise UserError(_('No hay inspecciones pendientes disponibles. Consulte el historial.'))
        self.env.cr.execute("""SELECT team.id,t.id FROM quality_alert_team team
            CROSS JOIN quality_point_test_type t
            WHERE (team.company_id IS NULL OR team.company_id=%s) AND t.technical_name='passfail'
            AND t.active ORDER BY team.company_id NULLS LAST,team.sequence,team.id LIMIT 1""",
            [self.company_id.id])
        row = self.env.cr.fetchone()
        if not row:
            raise UserError(_('Falta un equipo de Calidad o el tipo aprobado/rechazado.'))
        return pending, False, *row

    def check_quality(self):
        guard(self, True, QUALITY)
        pending, point, _team, _kind = self._qa_pending()
        action = form('cerro.qa.check', _('Registrar inspección'), 'new_check', self)
        action['context'].update(default_check_id=pending.id, default_point_id=point)
        return action

    def button_quality_alert(self):
        guard(self, True, QUALITY)
        lock(self)
        failed = self.check_ids.filtered(lambda c: c.quality_state == 'fail' and c.company_id == self.company_id)
        if not failed:
            raise UserError(_('No hay controles rechazados para esta operación.'))
        alerts = self.quality_alert_ids
        for check in failed:
            if check not in alerts.check_id:
                scoped(self.env['quality.alert']).create(dict(
                    company_id=self.company_id.id, picking_id=self.id, check_id=check.id,
                    team_id=check.team_id.id, user_id=self.env.uid, name='QA-%s-%s' % (self.id, check.id),
                    description=escape(check.additional_note or _('Inspección rechazada'))))
        return self.open_quality_alert_picking()


class Inspection(models.TransientModel):
    _name = 'cerro.qa.check'
    _description = 'Resultado de inspección por operación'

    picking_id = fields.Many2one('stock.picking', required=True, readonly=True)
    check_id = fields.Many2one('quality.check', readonly=True)
    point_id = fields.Many2one('quality.point', readonly=True)
    result = fields.Selection([('pass', 'Aprobado'), ('fail', 'Rechazado')], required=True)
    note = fields.Text()

    def action_apply(self):
        self.ensure_one()
        self.check_access('write')
        picking = self.picking_id
        guard(picking, True, QUALITY)
        lock(picking)
        pending, point, team, kind = picking._qa_pending()
        if pending != self.check_id or point != self.point_id.id:
            raise UserError(_('La inspección cambió. Abra nuevamente el control.'))
        if self.result == 'fail' and not (self.note or '').strip():
            raise UserError(_('Indique la causa del rechazo.'))
        values = dict(quality_state=self.result, control_date=fields.Datetime.now(),
                      user_id=self.env.uid, additional_note=self.note or False)
        if pending:
            scoped(pending).write(values)
        else:
            scoped(self.env['quality.check']).create(dict(values,
                name='QA-%s-%s' % (picking.id, point or 'manual'), picking_id=picking.id,
                point_id=point, team_id=team, test_type_id=kind, measure_on='operation',
                company_id=picking.company_id.id))
        return {'type': 'ir.actions.client', 'tag': 'reload'}
