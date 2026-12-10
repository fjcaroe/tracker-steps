"""Verify the installed price warning release and its effective exclusion form."""
import json
from pathlib import Path

from lxml import etree
from odoo.modules.module import get_module_path
from native_business_profile import scoped_business_environment
from producer_advance_checks import verify_ui


try:
    name = 'step_producer_advances'
    version = EXPECTED[name]
    installed = env['ir.module.module'].search([('name', '=', name), ('state', '=', 'installed')])
    assert installed.latest_version == version
    assert Path(get_module_path(name)).resolve() == (Path(ROOT) / name).resolve()
    business = scoped_business_environment(env)
    ui = verify_ui(business)
    wizard = business['step.producer.advance.prepare']
    form = business.ref('step_producer_advances.advance_prepare_form')
    view = etree.fromstring(wizard.get_view(form.id, 'form')['arch'])
    assert view.xpath("//field[@name='excluded_product_ids']")
    assert view.xpath("//button[@name='action_prepare']")
    print('MANAGEMENT_REGISTRY_OK ' + json.dumps({
        'ticket': 305, 'version': version, 'ui': ui, 'exclusions': True, 'prepare_button': True,
    }))
finally:
    env.cr.rollback()
