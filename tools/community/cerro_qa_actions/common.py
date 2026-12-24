from odoo import _
from odoo.exceptions import AccessError, UserError

from .policy import isolated

# Only server code can place an object with this identity in the ORM context.
_TOKEN = object()


def ensure_qa(env):
    env.cr.execute('SHOW listen_addresses')
    address = env.cr.fetchone()[0]
    neutralized = env['ir.config_parameter'].sudo().get_param('database.is_neutralized')
    if not isolated(env.cr.dbname, neutralized, address):
        raise AccessError(_('Estas operaciones requieren la copia neutralizada y aislada de QA.'))


def preflight(env):
    ensure_qa(env)
    conflicts = ['step_packing_reception_revision', 'quality_control', 'step_dispatch_guide',
                 'l10n_cl_edi_stock', 'step_hr_contract_lifecycle', 'step_payroll_contract_cause',
                 'l10n_cl_edi_factoring', 'documents_account', 'step_inventory_packing']
    if env['ir.module.module'].search_count([('name', 'in', conflicts),
            ('state', 'in', ['installed', 'to install', 'to upgrade'])]):
        raise UserError(_('Hay un proveedor operativo en conflicto con las acciones de QA.'))
    for name in ('quality.alert.team', 'quality.point.test_type', 'step.dispatch.guide.line',
                 'step.hr.termination.cause', 'step.hr.contract.expiry',
                 'step.reception.product.correction', 'step.fruit.receipt.reversal'):
        if name in env:
            raise UserError(_('Ya existe un proveedor de %s.', name))
        env.cr.execute('SELECT to_regclass(%s)', ['public.' + name.replace('.', '_')])
        if not env.cr.fetchone()[0]:
            raise UserError(_('No se encontró la tabla original de %s.', name))
    for module in ('step_cerro_receipt_form', 'step_cerro_pricelist_scope'):
        if not env['ir.module.module'].search_count([('name', '=', module), ('state', '=', 'installed')]):
            raise UserError(_('Falta el proveedor certificado %s.', module))
    if not hasattr(env['stock.picking'], '_cerro_accepts_checked_quality'):
        raise UserError(_('Falta el adaptador de validación de Calidad en Recepción.'))


def guard(record, write=False, group=None):
    record.ensure_one()
    ensure_qa(record.env)
    record.check_access('write' if write else 'read')
    if record.company_id != record.env.company or (group and not record.env.user.has_group(group)):
        raise AccessError(_('Revise la compañía activa y su perfil para esta acción.'))


def lock(picking):
    picking.env.cr.execute('SELECT id FROM stock_picking WHERE id=%s FOR UPDATE', [picking.id])
    if not picking.env.cr.fetchone():
        raise UserError(_('La transferencia ya no existe.'))
    picking.invalidate_recordset()


def scoped(record):
    return record.with_context(_cerro_qa_write=_TOKEN)


def trusted(record):
    return record.env.context.get('_cerro_qa_write') is _TOKEN


def form(record, title, xml, picking):
    return {'type': 'ir.actions.act_window', 'name': title, 'res_model': record,
            'target': 'new', 'views': [(picking.env.ref('step_cerro_qa_actions.' + xml).id, 'form')],
            'context': {'default_picking_id': picking.id}}


def qa_form(result):
    # Legacy extensions are applied only after installation. Keep the scoped QA
    # controls instead of exposing a second set of unlabelled fiscal actions.
    arch, view = result
    marked = {node.get('name') for node in arch.xpath(".//button[@data-cerro-qa='1']")}
    for node in arch.xpath(".//button[@type='object'][not(@data-cerro-qa)]"):
        if node.get('name') in marked and not node.xpath('ancestor::field'):
            node.getparent().remove(node)
    return arch, view
