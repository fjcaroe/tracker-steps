import re

from odoo import api, fields, models, _
from odoo.exceptions import UserError, ValidationError

DTE_FIELDS = {'l10n_cl_dte_email': 'Correo DTE',
    'l10n_cl_sii_regional_office': 'Oficina regional SII',
    'l10n_cl_company_activity_ids': 'Actividades económicas',
    'l10n_cl_dte_resolution_number': 'Número de resolución SII',
    'l10n_cl_dte_resolution_date': 'Fecha de resolución SII'}

_RECORD_EXTERNAL_PURCHASE = object()


class Company(models.Model):
    _inherit = 'res.company'

    step_sii_configuration_pending = fields.Boolean(compute='_compute_step_sii_configuration')
    step_sii_missing_configuration = fields.Char(compute='_compute_step_sii_configuration')

    def _step_sii_missing_fields(self):
        self.ensure_one()
        if self.l10n_cl_dte_service_provider not in ('SII','SIITEST'):
            return []
        return [name for name in DTE_FIELDS if not self[name]]

    @api.depends('l10n_cl_dte_service_provider', *DTE_FIELDS)
    def _compute_step_sii_configuration(self):
        for company in self:
            missing=company._step_sii_missing_fields()
            company.step_sii_configuration_pending=bool(missing)
            company.step_sii_missing_configuration=', '.join(_(DTE_FIELDS[name]) for name in missing)

    def _step_check_sii_resolution(self):
        for company in self:
            missing=set(company._step_sii_missing_fields()) & {'l10n_cl_dte_resolution_number','l10n_cl_dte_resolution_date'}
            if missing:
                labels=', '.join(_(DTE_FIELDS[name]) for name in DTE_FIELDS if name in missing)
                raise UserError(_('Complete la configuración DTE de la empresa antes de procesar el documento con SII: %s',labels))


class Move(models.Model):
    _inherit = 'account.move'

    step_external_purchase_dte = fields.Boolean('Factura emitida fuera de Odoo', copy=False, tracking=True,
        help='Registra contablemente el DTE 46 existente con su folio original.')

    def _is_external_purchase_dte(self):
        self.ensure_one()
        return (self.step_external_purchase_dte and self.move_type == 'in_invoice'
                and self.journal_id.type == 'purchase' and self.journal_id.l10n_latam_use_documents
                and self.company_id.account_fiscal_country_id.code == 'CL'
                and self.l10n_latam_document_type_id.country_id.code == 'CL'
                and self.l10n_latam_document_type_id.code == '46')

    @api.depends('step_external_purchase_dte', 'move_type', 'company_id.account_fiscal_country_id')
    def _compute_l10n_latam_manual_document_number(self):
        return super()._compute_l10n_latam_manual_document_number()

    def _is_manual_document_number(self):
        return self._is_external_purchase_dte() or super()._is_manual_document_number()

    def _external_purchase_folio(self):
        self.ensure_one()
        number = self.l10n_latam_document_number or ''
        return number.lstrip('0') if re.fullmatch('[0-9]+', number) else ''

    @api.constrains('step_external_purchase_dte', 'move_type', 'journal_id', 'company_id', 'l10n_latam_document_type_id')
    def _check_external_purchase_dte(self):
        if any(not move._is_external_purchase_dte() for move in self.filtered('step_external_purchase_dte')):
            raise ValidationError(_('El registro externo corresponde a una factura de compra chilena de tipo 46.'))

    def write(self, vals):
        if 'step_external_purchase_dte' in vals and any(
                move.state != 'draft' and move.step_external_purchase_dte != bool(vals['step_external_purchase_dte'])
                for move in self):
            raise UserError(_('El origen de una factura registrada se conserva.'))
        return super().write(vals)

    def _post(self, soft=True):
        external = self.filtered('step_external_purchase_dte')
        if not external:
            return super()._post(soft=soft)
        external._check_external_purchase_dte()
        roots = external.mapped('company_id.root_id')
        self.env.cr.execute('SELECT id FROM res_company WHERE id=ANY(%s) ORDER BY id FOR NO KEY UPDATE', [roots.ids])
        self.env.cr.execute('UPDATE res_company SET write_date=write_date WHERE id=ANY(%s)', [sorted(roots.ids)])
        seen = set()
        for move in external:
            folio = move._external_purchase_folio()
            if not folio:
                raise UserError(_('Indique el folio original del DTE 46 emitido fuera de Odoo.'))
            if move.l10n_cl_sii_send_file or move.l10n_cl_dte_status not in (False, 'manual'):
                raise UserError(_('La factura ya tiene un flujo de emisión electrónica en Odoo.'))
            root = move.company_id.root_id
            key = (root.id, folio)
            prefix = move.l10n_latam_document_type_id.doc_code_prefix
            unpadded = f'{prefix} {folio}' if prefix else folio
            duplicate = self.sudo().search_count([('id', '!=', move.id), ('company_id', 'child_of', root.id),
                ('state', 'in', ('posted', 'cancel')), ('move_type', '=', 'in_invoice'),
                ('l10n_latam_document_type_id.code', '=', '46'), ('name', 'in', [move.name, unpadded])], limit=1)
            if key in seen or duplicate:
                raise UserError(_('Ya existe un DTE 46 con ese folio en la empresa emisora.'))
            seen.add(key)
        ordinary = self - external
        posted = super(Move, ordinary)._post(soft=soft) if ordinary else ordinary
        result = super(Move, external.with_context(_step_external_purchase=_RECORD_EXTERNAL_PURCHASE))._post(soft=soft)
        external_posted = result.with_env(self.env).filtered(lambda move: move.state == 'posted')
        external_posted.write({'l10n_cl_dte_status': 'manual'})
        return posted | result.with_env(self.env)

    def _l10n_cl_edi_post_validation(self):
        # Preserve the provider's checks, including email requirements and the
        # native exceptions for document types; no real document is sent here.
        result=super()._l10n_cl_edi_post_validation()
        self.company_id._step_check_sii_resolution()
        return result


class ChileDocumentType(models.Model):
    _inherit = 'l10n_latam.document.type'

    def _is_doc_type_vendor(self):
        if self.env.context.get('_step_external_purchase') is _RECORD_EXTERNAL_PURCHASE and self.code == '46':
            # In the native posting hook this predicate means "generate our
            # own DTE". The stored document type stays 46 for fiscal reports.
            return False
        return super()._is_doc_type_vendor()
