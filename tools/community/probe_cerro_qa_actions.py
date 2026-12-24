"""Read-only inventory from an isolated Odoo shell. No credentials or business rows in output."""
import json
from lxml import etree

# Use the actual XML IDs, not database IDs from an older pilot.
ORIGINS = {
    'stock.picking': (
        'step_dispatch_guide.view_picking_form_dispatch_guide',
        'l10n_cl_edi_stock.view_picking_edi_form',
        'quality_control.stock_picking_view_form_inherit_quality',
        'step_packing_reception_revision.process_reception_product_correction_form',
        'step_packing_reception_revision.view_process_receipt_reversal',
    ),
    'account.move': ('documents_account.account_move_view_form', 'l10n_cl_edi_factoring.account_view_invoice_form'),
    'res.partner': ('step_inventory_packing.view_partner_form_container_location',),
    'hr.contract': ('step_payroll_contract_cause.view_contract_expiry_button',),
}
FORMS = {
    'stock.picking': 'stock.view_picking_form',
    'account.move': 'account.view_move_form',
    'hr.contract': 'hr_contract.hr_contract_view_form',
    'res.partner': 'base.view_partner_form',
}


def buttons(xml):
    root = etree.fromstring(xml.encode(), parser=etree.XMLParser(resolve_entities=False, no_network=True))
    return {node.get('name') for node in root.xpath(".//button[@type='object'][@name]")
            if not any(parent.tag == 'field' and parent.get('position') is None
                       for parent in node.iterancestors())}


def inventory(env):
    env.cr.execute('SHOW listen_addresses')
    if (env.cr.dbname not in ('qa_community', 'qa_community_rehearsal') or env.cr.fetchone()[0]
            or env['ir.config_parameter'].sudo().get_param('database.is_neutralized') != 'true'):
        raise RuntimeError('Requires a neutralized, socket-only Community pilot')
    result = {'missing_origins': [], 'original': {}, 'unresolved': {}, 'coverage': {}, 'view_errors': []}
    installed = env['ir.module.module'].search_count([
        ('name', '=', 'step_cerro_qa_actions'), ('state', '=', 'installed')])
    try:
        for model, xmlids in ORIGINS.items():
            methods = set()
            for xmlid in xmlids:
                view = env.ref(xmlid, raise_if_not_found=False)
                if not view or not view.exists() or view.model != model:
                    result['missing_origins'].append(xmlid)
                    continue
                methods.update(buttons(view.with_context(lang='en_US').arch_db))
            result['original'][model] = sorted(methods)
            result['unresolved'][model] = sorted(name for name in methods if not callable(getattr(env[model], name, None)))
        if installed:
            from odoo.addons.step_cerro_qa_actions.policy import CANDIDATES
            users = env['res.users'].search([('active', '=', True), ('share', '=', False), ('id', '!=', 1)])
            for model, names in CANDIDATES.items():
                seen = {name: 0 for name in names}
                view_id = env.ref(FORMS[model]).id
                for user in users:
                    for company in user.company_ids:
                        obj = env[model].with_user(user).with_context(allowed_company_ids=[company.id])
                        if not obj.has_access('read'):
                            continue
                        try:
                            with env.cr.savepoint():
                                info = obj.get_views([(view_id, 'form')], options={'toolbar': True})
                                xml = info['views']['form']['arch']
                                visible = buttons(xml)
                                if model != 'hr.contract':
                                    rendered = etree.fromstring(xml.encode()).xpath(
                                        ".//button[@type='object' and not(ancestor::field)]/@name")
                                    if any(rendered.count(name) > 1 for name in names):
                                        raise ValueError('Duplicate QA action')
                                for name in names:
                                    if name in visible and callable(getattr(obj, name, None)):
                                        seen[name] += 1
                        except Exception as error:
                            result['view_errors'].append([model, type(error).__name__])
                result['coverage'][model] = seen
        result['installed'] = bool(installed)
        return result
    finally:
        env.cr.rollback()


if globals().get('__name__') == '__main__' or 'env' in globals():
    result = inventory(env)
    print('CERRO_QA_ACTIONS', json.dumps(result, sort_keys=True))
    if result['installed']:
        coverage = [count for methods in result['coverage'].values() for count in methods.values()]
        if (result['missing_origins'] or result['view_errors'] or any(result['unresolved'].values())
                or len(coverage) != 18 or not all(coverage)):
            raise RuntimeError('Incomplete role or view coverage')
