"""Review existing records without migrating bills or issuing contracts."""
from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.addons.step_cerro_pack_reports.models import HistoricalRecord

from .common import guard
from .dispatch import guides


class Document(HistoricalRecord, models.Model):
    _name = 'hr.labor.document'
    _description = 'Documentos emitidos del contrato'
    _auto = False
    _log_access = True
    _order = 'id desc'

    name = fields.Char(readonly=True)
    contract_id = fields.Many2one('hr.contract', readonly=True)
    company_id = fields.Many2one('res.company', readonly=True)
    generated_date = fields.Datetime(readonly=True)
    pdf_attachment_id = fields.Many2one('ir.attachment', readonly=True)
    state = fields.Selection([('draft', 'Borrador'), ('generated', 'Generado'),
                              ('sent_to_sign', 'Enviado a firma'), ('signed', 'Firmado'),
                              ('cancelled', 'Anulado')], readonly=True)

    def _check_removed_columns(self, log=False):
        return None


class Contract(models.Model):
    _inherit = 'hr.contract'

    def action_view_documents(self):
        guard(self)
        self.env['hr.labor.document'].check_access('read')
        return {'type': 'ir.actions.act_window', 'name': _('Documentos del contrato'),
                'res_model': 'hr.labor.document', 'domain': [('contract_id', '=', self.id),
                ('company_id', '=', self.company_id.id)],
                'views': [(self.env.ref('step_cerro_qa_actions.document_list').id, 'list')],
                'context': {'create': False, 'edit': False, 'delete': False}}


class Production(models.Model):
    _inherit = 'step.packing.production'
    purchase_bill_id = fields.Many2one('account.move', readonly=True)


class Move(models.Model):
    _inherit = 'account.move'

    dispatch_guide_ids = fields.One2many('step.dispatch.guide', 'invoice_id', readonly=True)
    dispatch_guide_count = fields.Integer(compute='_qa_count_guides')
    step_fruit_origin_order_ids = fields.One2many('step.packing.production', 'purchase_bill_id', readonly=True)
    step_fruit_migrated_proforma_id = fields.Many2one('purchase.order', readonly=True, copy=False)
    step_fruit_proforma_id = fields.Many2one('purchase.order', readonly=True, copy=False)
    step_can_migrate_fruit_bill = fields.Boolean(compute='_qa_can_review')

    _qa_links = frozenset({'step_fruit_proforma_id', 'step_fruit_migrated_proforma_id',
                           'step_fruit_origin_order_ids', 'dispatch_guide_ids'})

    @api.model_create_multi
    def create(self, vals_list):
        if any(any(row.get(key) or self.env.context.get('default_' + key)
                   for key in self._qa_links) for row in vals_list):
            raise AccessError(_('Los vínculos de fruta se conservan desde su documento de origen.'))
        return super().create(vals_list)

    def write(self, values):
        if self._qa_links.intersection(values):
            raise AccessError(_('No se modifican los vínculos históricos de facturación.'))
        return super().write(values)

    @api.depends('dispatch_guide_ids')
    def _qa_count_guides(self):
        for invoice in self:
            invoice.dispatch_guide_count = len(invoice.dispatch_guide_ids)

    @api.depends('state', 'move_type', 'posted_before', 'step_fruit_proforma_id', 'step_fruit_origin_order_ids')
    @api.depends_context('uid')
    def _qa_can_review(self):
        enabled = (self.env.user.has_group('stock.group_stock_user')
                   and self.env.user.has_group('account.group_account_manager'))
        for invoice in self:
            invoice.step_can_migrate_fruit_bill = bool(enabled and invoice.move_type == 'in_invoice'
                and invoice.state == 'draft' and not invoice.posted_before and not invoice.step_fruit_proforma_id
                and invoice.step_fruit_origin_order_ids)

    def action_view_dispatch_guides(self):
        return guides(self, 'invoice_id')

    def action_fruit_review_proforma(self):
        guard(self, group='account.group_account_manager')
        if not self.step_can_migrate_fruit_bill:
            raise UserError(_('Seleccione un borrador de fruta con OT que nunca se haya contabilizado.'))
        orders = self.step_fruit_origin_order_ids
        orders.check_access('read')
        if orders.company_id != self.company_id or len({row.date.strftime('%Y-%m') for row in orders}) != 1:
            raise UserError(_('Las OT deben corresponder al mismo mes y compañía.'))
        return {'type': 'ir.actions.act_window', 'name': _('Revisar OT de fruta antes de la proforma'),
                'res_model': orders._name, 'views': [(self.env.ref('step_cerro_qa_actions.order_list').id, 'list')],
                'domain': [('id', 'in', orders.ids), ('company_id', '=', self.company_id.id)],
                'context': {'create': False, 'edit': False, 'delete': False}}
