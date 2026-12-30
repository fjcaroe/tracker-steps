"""Check the exact extension, native menu/form and reported cases in copies."""
from importlib import import_module
import json
from pathlib import Path

from odoo.tools import config


try:
    for name, version in EXPECTED.items():
        addon = env['ir.module.module'].search([('name', '=', name)])
        assert addon.state == 'installed' and addon.latest_version == version
        assert Path(import_module('odoo.addons.' + name).__file__).resolve().parent == Path(ROOT) / name
    users = env['res.users'].search([('share', '=', False), ('id', '!=', 1)]).filtered(
        lambda user: user.has_group('hr_payroll.group_hr_payroll_manager'))
    assert users
    scoped = env(user=users[:1], su=False, context=dict(env.context, allowed_company_ids=users[:1].company_ids.ids))
    menus = scoped['ir.ui.menu'].browse(list(scoped['ir.ui.menu']._visible_menu_ids()))
    assert menus.filtered(lambda menu: menu.action and menu.action._name == 'ir.actions.act_window'
                          and menu.action.res_model == 'hr.payslip')
    previous = config['test_enable']
    config['test_enable'] = True
    try:
        from odoo.tests import Form
    finally:
        config['test_enable'] = previous
    Form(scoped['hr.payslip'].search([], limit=1) or scoped['hr.payslip'])
    if env.cr.dbname.startswith('MANAGEMENT_QA_SYS_'):
        plan = json.loads((Path(PROBE_TOOLS).parents[1] / 'payroll-refresh-cases.json').read_text())
        assert plan
        for case in plan:
            manager = users.filtered(lambda user: case['company_id'] in user.company_ids.ids)[:1]
            assert manager
            business = env(user=manager, su=False, context=dict(env.context, allowed_company_ids=[case['company_id']]))
            slip = business['hr.payslip'].browse(case['payslip_id']).exists()
            assert slip and slip.state in ('draft', 'verify') and slip.company_id.id == case['company_id']
            original_inputs = slip.input_line_ids.read(['input_type_id', 'amount', 'name'])
            slip.compute_sheet()
            work = slip.worked_days_line_ids.filtered(lambda line: line.work_entry_type_id.code == 'WORK100')
            assert sum(work.mapped('number_of_days')) == case['expected_days']
            if not case['expected_days']:
                assert sum(work.mapped('amount')) == 0
                basic = slip.line_ids.filtered(lambda line: line.code == 'BASIC')
                assert not sum(basic.mapped('total'))
            assert slip.input_line_ids.read(['input_type_id', 'amount', 'name']) == original_inputs
            before = slip.worked_days_line_ids.read(['work_entry_type_id', 'number_of_days', 'number_of_hours', 'amount'])
            slip.compute_sheet()
            assert slip.worked_days_line_ids.read(['work_entry_type_id', 'number_of_days', 'number_of_hours', 'amount']) == before
        print('PAYROLL_REFRESH_REPORTED_CASES_OK count=' + str(len(plan)))
    print('MANAGEMENT_REGISTRY_OK ' + json.dumps({'tickets': [394, 395], 'versions': EXPECTED,
        'native_menu_and_form': True, 'production_business_writes': False}))
finally:
    env.cr.rollback()
