"""Read installed nursery/mobile/payroll capabilities without exposing credentials."""
import argparse
from pathlib import Path

from move_ecoplantas_to_development import odoo


SOURCE = """
import json
from odoo.modules.module import get_module_path

names = ['step_nursery_operations', 'step_maquinaria_movil', 'step_hr_remuneration_book',
         'l10n_cl_simpledigital_payroll', 'step_helpdesk_whatsapp']
report = {'modules': env['ir.module.module'].sudo().search_read(
    [('name', 'in', names)], ['name', 'state', 'latest_version'])}
report['sources'] = {name: get_module_path(name) for name in names}
company = env['res.company'].search([('step_nursery_company', '=', True)], limit=1)
report['nursery_company_id'] = company.id
for model, term in [('hr.employee', ('social', 'ssp', 'reforma', 'pension')),
                    ('hr.payslip', ('social', 'ssp', 'reforma', 'fapp')),
                    ('hr.salary.rule', ('libro', 'lre', 'reforma'))]:
    if model in env:
        report[model + '_fields'] = {name: field.string for name, field in env[model]._fields.items()
                                    if any(part in name.lower() for part in term)}
if company:
    report['machine_count'] = env['fleet.vehicle'].search_count([('company_id', '=', company.id), ('es_maquina', '=', True)])
    report['operator_count'] = env['hr.employee'].search_count([('company_id', '=', company.id), ('is_tractorista', '=', True)])
    report['labor_count'] = env['step.labor'].search_count([('company_id', '=', company.id), ('es_maquina', '=', True)])
    report['maquila_order_count'] = env['mrp.production'].search_count([
        ('company_id', '=', company.id), ('step_nursery_custody_id', '!=', False)])
print('PENDING_DELIVERY_AUDIT ' + json.dumps(report, ensure_ascii=False))
env.cr.rollback()
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=Path("/etc/dev_odoo18.conf"))
    parser.add_argument("--database", default="LAB_TAREAS")
    parser.add_argument("--os-user", default="odoo")
    parser.add_argument("--log", type=Path, required=True)
    args = parser.parse_args()
    output = odoo(args.config, args.database, args.os_user, "/opt/odoo18/odoo-bin", args.log, SOURCE)
    for line in output.splitlines():
        if line.startswith("PENDING_DELIVERY_AUDIT "):
            print(line)


if __name__ == "__main__":
    main()
