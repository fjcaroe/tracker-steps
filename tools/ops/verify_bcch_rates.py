"""Verify the native Chilean currency settings and a rollback-only rate update."""
import json
from pathlib import Path

from lxml import etree
from odoo.modules.module import get_module_path


try:
    name = 'step_account_bcch_rates'
    module = env['ir.module.module'].search([('name', '=', name), ('state', '=', 'installed')])
    assert module.latest_version == EXPECTED[name]
    assert Path(get_module_path(name)).resolve() == Path(ROOT) / name
    action = env.ref('base.action_currency_form')
    assert env.ref('account.menu_action_currency_form').action == action
    model = env['res.currency']
    form = etree.fromstring(model.get_view(
        view_id=env.ref('base.view_currency_form').id, view_type='form')['arch'])
    assert form.xpath('//field[@name="rate_ids"]')
    settings = env['res.config.settings']
    settings_form = etree.fromstring(settings.get_view(
        view_id=env.ref('account.res_config_settings_view_form').id, view_type='form')['arch'])
    for key in ('currency_provider', 'currency_interval_unit'):
        assert settings_form.xpath('//field[@name=$name]', name=key)
    assert settings_form.xpath('//button[@name="update_currency_rates_manually"]')
    cron = env.ref('currency_rate_live.ir_cron_currency_update')
    companies = env['res.company'].search([
        ('parent_id', '=', False), ('currency_provider', '=', 'mindicador'),
        ('currency_interval_unit', '=', 'daily'), ('currency_id.name', '=', 'CLP'),
    ])
    assert companies
    assert (cron.interval_number, cron.interval_type, cron.nextcall.hour) == (1, 'days', 16)
    values = companies[:1]._parse_mindicador_data(env['res.currency'].search([]))
    assert 'USD' in values and values['USD'][0] > 0
    test = env.cr.dbname.startswith('MANAGEMENT_QA_')
    apply = globals().get('APPLY_BCCH_RATES', False)
    if apply:
        assert env.cr.dbname in ('LAB_TAREAS', 'QA-CERROELPLOMO', 'CERRO_EL_PLOMO') and not test
    if test or apply:
        for company in companies:
            scoped = settings.with_company(company).create({'company_id': company.id})
            scoped.update_currency_rates_manually()
            rate = env['res.currency.rate'].search([
                ('company_id', '=', company.id), ('currency_id.name', '=', 'USD'),
                ('name', '=', values['USD'][1]),
            ])
            assert len(rate) == 1 and rate.rate > 0
            scoped.update_currency_rates_manually()
            assert env['res.currency.rate'].search_count([
                ('company_id', '=', company.id), ('currency_id.name', '=', 'USD'),
                ('name', '=', values['USD'][1]),
            ]) == 1
    if apply:
        env.cr.commit()
    print('MANAGEMENT_REGISTRY_OK ' + json.dumps({
        'module': name, 'version': EXPECTED[name], 'menu': True, 'form': True,
        'provider': 'mindicador', 'cron_active': cron.active,
        'observation_dates': {code: item[1] for code, item in values.items()},
        'native_update_and_retry_in_copy': test,
        'official_update_applied_live': apply,
    }))
finally:
    env.cr.rollback()
