"""Read installed master forms and relations; all writes are tested only in copies."""
import importlib
import json
from pathlib import Path
from lxml import etree

for name, version in EXPECTED.items():
    module = env['ir.module.module'].search([('name', '=', name)])
    assert module.state == 'installed' and module.latest_version == version
    assert Path(importlib.import_module('odoo.addons.' + name).__file__).resolve().parent == Path(ROOT) / name
for model, names in [('step.fruit.color', ['species_ids', 'color_group_id']),
                     ('step.management.fruit.caliber', ['species_ids', 'measure_range', 'weight_grams'])]:
    for kind in ('list', 'form'):
        arch = etree.fromstring(env[model].get_view(view_type=kind)['arch'])
        for field in names:
            assert arch.xpath('//field[@name="%s"]' % field)
assert env['step.fruit.color'].fields_get(['code'])['code']['string'] == 'Código RGB'
for model in ('step.fruit.color', 'step.management.fruit.caliber', 'step.packing.caliber.group'):
    assert env['ir.model'].search([('model', '=', model)]).state == 'base'
for name in ('packing_color_groups', 'export_color_groups'):
    assert env.ref('step_packing_fruit_masters.' + name).action.res_model == 'step.fruit.color.group'
assert env.ref('step_packing_operations.menu_packing_config_caliber_group').action.res_model == 'step.packing.caliber.group'
print('MANAGEMENT_REGISTRY_OK ' + json.dumps({'tickets': [247, 248, 249], 'versions': EXPECTED,
    'forms': True, 'menus': True, 'original_master_models': True, 'writes': False}))
env.cr.rollback()
