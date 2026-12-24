"""Community navigation and contract expiry for the isolated pilot."""
from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.addons.step_cerro_pack_reports.models import HistoricalRecord

from .common import qa_form, ensure_qa, guard, scoped, trusted

MANAGER = 'hr_contract.group_hr_contract_manager'


class Location(models.Model):
    _inherit = 'stock.location'

    step_producer_id = fields.Many2one('res.partner', readonly=True, copy=False, ondelete='restrict')

    @api.model_create_multi
    def create(self, rows):
        if not trusted(self) and (self.env.context.get('default_step_producer_id')
                                  or any(row.get('step_producer_id') for row in rows)):
            raise AccessError(_('Genere la ubicación desde el productor.'))
        return super().create(rows)

    def write(self, vals):
        if 'step_producer_id' in vals:
            raise AccessError(_('La relación con el productor se conserva.'))
        if {'usage', 'company_id'}.intersection(vals) and any(
                row.step_producer_id and (vals.get('usage', row.usage) != 'internal'
                or vals.get('company_id', row.company_id.id) != row.company_id.id) for row in self):
            raise UserError(_('La ubicación debe seguir siendo interna y de su compañía.'))
        return super().write(vals)


class Partner(models.Model):
    _inherit = 'res.partner'

    @api.model
    def _get_view(self, view_id=None, view_type='form', **options):
        result = super()._get_view(view_id, view_type, **options)
        return qa_form(result) if view_type == 'form' else result


    def action_step_container_location(self):
        self.ensure_one()
        ensure_qa(self.env)
        self.check_access('read')
        company = self.env.company
        if (self.company_id and self.company_id != company) or not self.env.user.has_group('stock.group_stock_user'):
            raise AccessError(_('Revise la compañía y el perfil de Inventario.'))
        if not self.is_productor or not self.active:
            raise UserError(_('Seleccione un productor activo.'))
        # Do not create a duplicate when the existing location is archived or hidden by a rule.
        self.env.cr.execute('SELECT id FROM res_partner WHERE id=%s FOR UPDATE', [self.id])
        self.env.cr.execute('SELECT id FROM stock_location WHERE step_producer_id=%s AND company_id=%s',
                            [self.id, company.id])
        location = self.env['stock.location'].browse([row[0] for row in self.env.cr.fetchall()])
        if location:
            location.check_access('read')
            if len(location) != 1 or not location.active or location.usage != 'internal':
                raise UserError(_('Revise las ubicaciones de envases existentes en Inventario.'))
        else:
            self.check_access('write')
            warehouse = self.env['stock.warehouse'].search([('company_id', '=', company.id)], order='id', limit=1)
            if not warehouse:
                raise UserError(_('Falta una bodega en la compañía activa.'))
            location = scoped(location).create({
                'name': _('Envases en productor: %s', self.display_name), 'usage': 'internal',
                'location_id': warehouse.view_location_id.id, 'company_id': company.id,
                'step_producer_id': self.id})
        return {'type': 'ir.actions.act_window', 'name': _('Envases en productor'),
                'res_model': 'stock.location', 'res_id': location.id, 'views': [(False, 'form')]}


class Cause(HistoricalRecord, models.Model):
    _name = 'step.hr.termination.cause'
    _description = 'Causal histórica de finiquito'
    _auto = False
    _log_access = True

    name = fields.Char(readonly=True)
    company_id = fields.Many2one('res.company', readonly=True)
    active = fields.Boolean(readonly=True)

    def _check_removed_columns(self, log=False):
        return None


class Contract(models.Model):
    _inherit = 'hr.contract'

    termination_cause_id = fields.Many2one('step.hr.termination.cause', readonly=True, copy=False, ondelete='restrict')

    @api.model_create_multi
    def create(self, rows):
        if self.env.context.get('default_termination_cause_id') or any(row.get('termination_cause_id') for row in rows):
            raise AccessError(_('Registre la causal desde el contrato.'))
        return super().create(rows)

    def write(self, vals):
        if not trusted(self) and ('termination_cause_id' in vals or
                (vals.get('state') == 'close' and any(row.state != 'close' for row in self))):
            raise UserError(_('Use Pasar a vencido y seleccione la causal de finiquito.'))
        return super().write(vals)

    def action_request_expiry(self):
        guard(self, True, MANAGER)
        if self.state != 'open' and (self.state != 'close' or self.termination_cause_id):
            raise UserError(_('El contrato ya no está pendiente de registrar una causal.'))
        return {'type': 'ir.actions.act_window', 'name': _('Registrar causal de finiquito en QA'),
                'res_model': 'step.hr.contract.expiry', 'target': 'new',
                'views': [(self.env.ref('step_cerro_qa_actions.expiry_form').id, 'form')],
                'context': {'default_contract_id': self.id}}


class Expiry(models.TransientModel):
    _name = 'step.hr.contract.expiry'
    _description = 'Registro de vencimiento en QA'

    contract_id = fields.Many2one('hr.contract', required=True, readonly=True, ondelete='cascade')
    company_id = fields.Many2one(related='contract_id.company_id')
    cause_id = fields.Many2one('step.hr.termination.cause', required=True)

    def action_confirm(self):
        self.ensure_one()
        self.check_access('write')
        contract = self.contract_id
        guard(contract, True, MANAGER)
        self.env.cr.execute('SELECT id FROM hr_contract WHERE id=%s FOR UPDATE', [contract.id])
        contract.invalidate_recordset()
        contract.action_request_expiry()
        cause = self.cause_id
        cause.check_access('read')
        if not cause.active or (cause.company_id and cause.company_id != contract.company_id):
            raise UserError(_('Seleccione una causal activa de la compañía.'))
        values = {'termination_cause_id': cause.id}
        if contract.state == 'open':
            values['state'] = 'close'
        scoped(contract).with_context(tracking_disable=True).write(values)
        return {'type': 'ir.actions.act_window_close'}


class Move(models.Model):
    _inherit = 'account.move'

    @api.model
    def _get_view(self, view_id=None, view_type='form', **options):
        result = super()._get_view(view_id, view_type, **options)
        return qa_form(result) if view_type == 'form' else result


    # Preserve original links, including when duplicating or reversing a move.
    l10n_cl_yielded_invoice_id = fields.Many2one('account.move', readonly=True, copy=False)
    l10n_cl_aec_entry_ids = fields.One2many('account.move', 'l10n_cl_yielded_invoice_id', readonly=True, copy=False)
    _links = frozenset({'l10n_cl_yielded_invoice_id', 'l10n_cl_aec_entry_ids'})

    @api.model_create_multi
    def create(self, rows):
        if any(row.get(key) or self.env.context.get('default_' + key) for row in rows for key in self._links):
            raise AccessError(_('La consulta de cesiones es de solo lectura.'))
        return super().create(rows)

    def write(self, vals):
        if self._links.intersection(vals):
            raise AccessError(_('La consulta de cesiones es de solo lectura.'))
        return super().write(vals)

    def action_view_documents_account_move(self):
        guard(self, group='documents.group_documents_user')
        attachments = self.env['ir.attachment']
        attachments.check_access('read')
        return {'type': 'ir.actions.act_window', 'name': _('Documentos del asiento o factura'),
                'res_model': 'ir.attachment', 'views': [(False, 'list'), (False, 'form')],
                'domain': [('res_model', '=', self._name), ('res_id', '=', self.id),
                           ('res_field', '=', False), ('company_id', 'in', [False, self.company_id.id])],
                'context': {'create': False, 'edit': False, 'delete': False}}

    def _open_yield(self, moves, title):
        moves.check_access('read')
        if not moves or moves.company_id != self.company_id or self in moves:
            raise UserError(_('No hay una cesión vinculada y accesible en esta compañía.'))
        action = {'type': 'ir.actions.act_window', 'name': title, 'res_model': 'account.move',
                  'views': [(False, 'form')], 'domain': [('id', 'in', moves.ids)],
                  'context': {'create': False, 'edit': False, 'delete': False}}
        if len(moves) == 1:
            action['res_id'] = moves.id
        else:
            action['views'].insert(0, (False, 'list'))
        return action

    def l10n_cl_button_yield_entry(self):
        guard(self)
        return self._open_yield(self.l10n_cl_aec_entry_ids, _('Asientos de cesión'))

    def l10n_cl_yield_invoice(self):
        guard(self)
        return self._open_yield(self.l10n_cl_yielded_invoice_id, _('Factura cedida'))
