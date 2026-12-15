"""Read installed nursery/mobile/payroll capabilities without exposing credentials."""
import argparse
from pathlib import Path

from move_ecoplantas_to_development import odoo


SOURCE = """
import json
from odoo.modules.module import get_module_path
CHECK_META = False

names = ['step_nursery_operations', 'step_maquinaria_movil', 'step_hr_remuneration_book',
         'l10n_cl_simpledigital_payroll', 'step_helpdesk_whatsapp']
report = {'modules': env['ir.module.module'].sudo().search_read(
    [('name', 'in', names)], ['name', 'state', 'latest_version'])}
report['sources'] = {name: get_module_path(name) for name in names}
company = (env['res.company'].search([('step_nursery_company', '=', True)], limit=1)
           if 'step_nursery_company' in env['res.company']._fields else env['res.company'])
report['nursery_company_id'] = company.id
for model, term in [('hr.employee', ('social', 'reforma', 'pension', 'previsional', 'afilia', 'incorpor')),
                    ('hr.contract', ('social', 'reforma', 'pension', 'previsional', 'afilia', 'incorpor')),
                    ('hr.payslip', ('social', 'ssp', 'reforma', 'fapp')),
                    ('hr.salary.rule', ('libro', 'lre', 'reforma'))]:
    if model in env:
        report[model + '_fields'] = {name: field.string for name, field in env[model]._fields.items()
                                    if any(part in (name.lower() + ' ' + str(field.string).lower()) for part in term)}
if company:
    report['machine_count'] = env['fleet.vehicle'].search_count([('company_id', '=', company.id), ('es_maquina', '=', True)])
    report['operator_count'] = env['hr.employee'].search_count([('company_id', '=', company.id), ('is_tractorista', '=', True)])
    report['labor_count'] = env['step.labor'].search_count([('company_id', '=', company.id), ('es_maquina', '=', True)])
    report['maquila_order_count'] = env['mrp.production'].search_count([
        ('company_id', '=', company.id), ('step_nursery_custody_id', '!=', False)])
if 'step.helpdesk.wa.channel' in env:
    required = ('app_id', 'account_id', 'phone_number_id', 'access_token', 'app_secret', 'verify_token')
    report['whatsapp'] = [{'id': channel.id, 'provider': channel.provider,
        'enabled': channel.enabled, 'outgoing_paused': channel.pause_outgoing,
        'missing_configuration_fields': [name for name in required if not channel[name]]}
        for channel in env['step.helpdesk.wa.channel'].sudo().search([])]
    messages = env['step.helpdesk.wa.message'].sudo()
    report['whatsapp_recent_messages'] = [dict(
        id=message.id, direction=message.direction, state=message.state, kind=message.kind,
        occurred_at=str(message.occurred_at), ticket_id=message.ticket_id.id,
        conversation_id=message.conversation_id.id, posted_to_ticket=bool(message.mail_message_id),
        attachment_present=bool(message.attachment_id), media_state=message.media_state,
    ) for message in messages.search([], order='id desc', limit=30)]
    report['whatsapp_event_states'] = {state: env['step.helpdesk.wa.event'].sudo().search_count([('state', '=', state)])
        for state in ('pending', 'done', 'failed')}
    report['whatsapp_template_count'] = env['step.helpdesk.wa.template'].sudo().search_count([('approved', '=', True)])
    if CHECK_META:
        from odoo.addons.step_helpdesk_whatsapp.provider import ProviderError
        report['whatsapp_meta_read_checks'] = []
        for channel in env['step.helpdesk.wa.channel'].sudo().search([('provider', '=', 'meta_cloud'), ('enabled', '=', True)]):
            health = {'id': channel.id, 'graph_version': channel.graph_version}
            try:
                data = channel._transport().templates()
                health.update(templates_api=True, approved_templates=sum(item.get('status') == 'APPROVED' for item in data))
                subscriptions = channel._transport().request('GET', channel.account_id + '/subscribed_apps')
                health['configured_app_subscribed'] = any(str(item.get('whatsapp_business_api_data', {}).get('id')) == channel.app_id
                    for item in subscriptions.get('data', []))
            except ProviderError as error:
                health['provider_error'] = error.code
            report['whatsapp_meta_read_checks'].append(health)
print('PENDING_DELIVERY_AUDIT ' + json.dumps(report, ensure_ascii=False))
env.cr.rollback()
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=Path("/etc/dev_odoo18.conf"))
    parser.add_argument("--database", default="LAB_TAREAS")
    parser.add_argument("--os-user", default="odoo")
    parser.add_argument("--log", type=Path, required=True)
    parser.add_argument("--check-meta", action="store_true", help="Read templates/subscriptions from Meta; never sends messages")
    args = parser.parse_args()
    source = SOURCE.replace("CHECK_META = False", "CHECK_META = " + repr(args.check_meta))
    output = odoo(args.config, args.database, args.os_user, "/opt/odoo18/odoo-bin", args.log, source)
    for line in output.splitlines():
        if line.startswith("PENDING_DELIVERY_AUDIT "):
            print(line)


if __name__ == "__main__":
    main()
