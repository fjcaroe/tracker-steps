"""Draft dispatches and offline QA exercises. Never calls an EDI endpoint."""
from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.addons.step_cerro_pack_reports.models import HistoricalRecord
from odoo.addons.step_cerro_receipt_form.models import ReceiptArchive

from .common import qa_form, form, guard, lock, scoped, trusted
from .policy import fingerprint, transition

STOCK = 'stock.group_stock_user'
PROTECTED = {'cerro_qa_state', 'cerro_qa_fingerprint', 'cerro_qa_reference'}


class Guide(ReceiptArchive, models.Model):
    _inherit = 'step.dispatch.guide'

    partner_id = fields.Many2one('res.partner', readonly=True)
    carrier_id = fields.Many2one('res.partner', readonly=True)
    invoice_id = fields.Many2one('account.move', readonly=True)
    currency_id = fields.Many2one('res.currency', readonly=True)
    external_folio = fields.Char(readonly=True)
    origin_address = fields.Char(readonly=True)
    destination_address = fields.Char(readonly=True)
    truck_plate = fields.Char(readonly=True)
    state = fields.Selection([('draft', 'Borrador'), ('confirmed', 'Confirmada'),
                              ('cancelled', 'Anulada')], readonly=True)
    line_ids = fields.One2many('step.dispatch.guide.line', 'guide_id', readonly=True)

    def _allows_receipt_stock(self):
        return trusted(self)


class GuideLine(HistoricalRecord, models.Model):
    _name = 'step.dispatch.guide.line'
    _description = 'Detalle original de despacho'
    _auto = False
    _log_access = True
    _rec_name = 'description'

    guide_id = fields.Many2one('step.dispatch.guide', readonly=True)
    company_id = fields.Many2one('res.company', readonly=True)
    product_id = fields.Many2one('product.product', readonly=True)
    product_uom_id = fields.Many2one('uom.uom', readonly=True)
    description = fields.Char(readonly=True)
    quantity = fields.Float(readonly=True)
    lot_id = fields.Many2one('stock.lot', readonly=True)

    def _check_removed_columns(self, log=False):
        return None

    def _allows_receipt_stock(self):
        return trusted(self)


def guides(record, field):
    guard(record)
    module = 'step_cerro_qa_actions.'
    return {'type': 'ir.actions.act_window', 'name': _('Guías de despacho'),
            'res_model': 'step.dispatch.guide',
            'views': [(record.env.ref(module + 'guide_list').id, 'list'),
                      (record.env.ref(module + 'guide_form').id, 'form')],
            'domain': [(field, '=', record.id), ('company_id', '=', record.company_id.id)],
            'context': {'create': False, 'edit': False, 'delete': False}}


class Picking(models.Model):
    _inherit = 'stock.picking'

    @api.model
    def _get_view(self, view_id=None, view_type='form', **options):
        result = super()._get_view(view_id, view_type, **options)
        return qa_form(result) if view_type == 'form' else result


    cerro_qa_state = fields.Selection([
        ('draft', 'Borrador de prueba'), ('confirmed', 'Confirmada en QA'),
        ('queued', 'Envío simulado'), ('checked', 'Integridad verificada en QA'),
    ], copy=False, readonly=True)
    cerro_qa_fingerprint = fields.Char(copy=False, readonly=True)
    cerro_qa_reference = fields.Char(copy=False, readonly=True)

    @api.model_create_multi
    def create(self, vals_list):
        if (any(PROTECTED.intersection(row) for row in vals_list)
                or any('default_' + key in self.env.context for key in PROTECTED)):
            raise AccessError(_('El ejercicio de guía debe comenzar desde una entrega.'))
        return super().create(vals_list)

    def write(self, vals):
        if PROTECTED.intersection(vals) and not trusted(self):
            raise AccessError(_('Cambie el estado mediante las acciones de la guía de prueba.'))
        return super().write(vals)

    def action_view_dispatch_guides(self):
        return guides(self, 'picking_id')

    def _qa_dispatch_source(self):
        guard(self, True, STOCK)
        if self.picking_type_code not in ('outgoing', 'internal') or self.state == 'cancel':
            raise UserError(_('Seleccione una entrega o traslado interno vigente.'))
        self.env.cr.execute("""SELECT 1 FROM stock_picking WHERE id=%s AND
            (NULLIF(l10n_latam_document_number,'') IS NOT NULL OR NULLIF(l10n_cl_dte_status,'') IS NOT NULL
             OR l10n_cl_draft_status)""", [self.id])
        if (self.env.cr.fetchone() or self.l10n_cl_sii_send_ident or self.l10n_cl_dte_file
                or self.l10n_cl_sii_send_file):
            raise UserError(_('Esta operación conserva documentación fiscal original.'))

    def action_create_dispatch_guide(self):
        self._qa_dispatch_source()
        result = form('cerro.qa.guide', _('Preparar guía interna de QA'), 'new_guide', self)
        partner = self.partner_id or self.company_id.partner_id
        result['context'].update(default_origin_address=self.location_id.complete_name,
            default_destination_address=(partner.contact_address or '').replace('\n', ', ').strip(', ')
            if self.picking_type_code == 'outgoing' else self.location_dest_id.complete_name)
        return result

    def _qa_payload(self):
        self._qa_dispatch_source()
        if self.picking_type_code != 'outgoing' or self.state != 'done' or self.company_id.country_id.code != 'CL':
            raise UserError(_('Seleccione una entrega realizada de una empresa chilena.'))
        rows = self.move_line_ids.filtered(lambda line: line.state == 'done' and line.quantity)
        try:
            return fingerprint([self.id, self.company_id.id, self.partner_id.id, self.name,
                                self.location_id.id, self.location_dest_id.id,
                                self.l10n_cl_delivery_guide_reason, str(self.date_done)],
                               [(line.id, line.product_id.id, line.product_uom_id.id,
                                 line.quantity, line.lot_id.id) for line in rows])
        except ValueError as error:
            raise UserError(_('Verifique las cantidades realizadas de la entrega.')) from error

    def _qa_guide_event(self, event):
        guard(self, True, STOCK)
        lock(self)
        digest = self._qa_payload()
        try:
            state = transition(event, self.cerro_qa_state, self.cerro_qa_fingerprint, digest)
        except ValueError as error:
            raise UserError(_('Cambió la entrega o la acción no corresponde al estado de QA.')) from error
        reference = 'QA-%s-%s' % (self.company_id.id, self.id)
        scoped(self).write({'cerro_qa_state': state, 'cerro_qa_reference': reference,
                            'cerro_qa_fingerprint': digest})
        return {'type': 'ir.actions.client', 'tag': 'reload'}

    def create_delivery_guide(self):
        return self._qa_guide_event('create')

    def l10n_cl_set_delivery_guide_to_draft(self):
        return self._qa_guide_event('reopen')

    def l10n_cl_confirm_draft_delivery_guide(self):
        return self._qa_guide_event('confirm')

    def l10n_cl_send_dte_to_sii(self):
        return self._qa_guide_event('submit')

    def l10n_cl_verify_dte_status(self):
        return self._qa_guide_event('verify')

    def print_delivery_guide_pdf(self):
        guard(self, group=STOCK)
        if not self.cerro_qa_state or self.cerro_qa_fingerprint != self._qa_payload():
            raise UserError(_('La guía de QA debe estar vigente para imprimir.'))
        return self.env.ref('step_cerro_qa_actions.print_guide').report_action(self)


class NewGuide(models.TransientModel):
    _name = 'cerro.qa.guide'
    _description = 'Preparar guía interna sin folio fiscal'

    picking_id = fields.Many2one('stock.picking', required=True, readonly=True)
    carrier_id = fields.Many2one('res.partner', required=True)
    truck_plate = fields.Char(required=True)
    origin_address = fields.Char(required=True)
    destination_address = fields.Char(required=True)

    def action_apply(self):
        self.ensure_one()
        self.check_access('write')
        picking = self.picking_id
        picking._qa_dispatch_source()
        lock(picking)
        picking._qa_dispatch_source()
        self.carrier_id.check_access('read')
        self.env.cr.execute('SELECT 1 FROM res_partner WHERE id=%s AND active AND step_carga',
                            [self.carrier_id.id])
        if not self.env.cr.fetchone():
            raise UserError(_('Elija un transportista activo del maestro de carga.'))
        if self.carrier_id.company_id and self.carrier_id.company_id != picking.company_id:
            raise AccessError(_('El transportista pertenece a otra compañía.'))
        if not all((s or '').strip() for s in (self.truck_plate, self.origin_address, self.destination_address)):
            raise UserError(_('Complete la patente y las direcciones.'))
        reference = 'QA-%s-%s' % (picking.company_id.id, picking.id)
        lines = []
        for move in picking.move_ids.filtered(lambda item: item.state != 'cancel'):
            quantity = move.quantity if picking.state == 'done' else move.product_uom_qty
            if quantity > 0:
                lots = move.move_line_ids.lot_id
                lines.append(dict(product_id=move.product_id.id, description=move.product_id.display_name,
                    product_uom_id=move.product_uom.id, quantity=quantity, company_id=picking.company_id.id,
                    lot_id=lots.id if len(lots) == 1 else False))
        if not lines:
            raise UserError(_('No hay cantidades para despachar.'))
        with self.env.cr.savepoint():
            self.env.cr.execute("SELECT 1 FROM step_dispatch_guide WHERE picking_id=%s AND state!='cancelled'",
                                [picking.id])
            if self.env.cr.fetchone():
                raise UserError(_('La transferencia ya tiene una guía vigente.'))
            partner = picking.partner_id or picking.company_id.partner_id
            guide = scoped(self.env['step.dispatch.guide']).create({
                'picking_id': picking.id, 'company_id': picking.company_id.id, 'partner_id': partner.id,
                'carrier_id': self.carrier_id.id, 'currency_id': picking.company_id.currency_id.id,
                'truck_plate': self.truck_plate.strip().upper(), 'name': reference, 'external_folio': reference,
                'origin_address': self.origin_address.strip(), 'destination_address': self.destination_address.strip(),
                'state': 'draft', 'date': fields.Date.context_today(self)})
            scoped(self.env['step.dispatch.guide.line']).create([dict(line, guide_id=guide.id) for line in lines])
        return dict(picking.action_view_dispatch_guides(), res_id=guide.id,
                    views=[(self.env.ref('step_cerro_qa_actions.guide_form').id, 'form')])
