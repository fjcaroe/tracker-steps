"""Apply the ticket-confirmed locations after checking the migration snapshot."""

import subprocess


def configure(base, options, database, source, opts, stage, *, new_stock_analytic):
    script = f"""
from odoo.addons.step_order_inventory_costs.setup import configure_consumption_types
configure_consumption_types(env)
if {new_stock_analytic!r}:
    env['ir.config_parameter'].sudo().set_param('stock_analytic.limit_validation_to_opt_in', '1')
env.cr.commit()
print('INVENTORY_ORDER_TYPES_CONFIGURED')
"""
    data = ['--data-dir=' + str(stage / 'data')] if database.startswith('MANAGEMENT_QA_') else []
    result = subprocess.run(
        base + ['shell'] + options + data + [
            '-d', database, '--db-filter=^' + database + '$',
            '--addons-path=' + str(source) + ',' + opts['addons_path'], '--log-level=error',
        ],
        input=script, text=True, capture_output=True,
    )
    (stage / ('inventory-order-types-' + database + '.log')).write_text(result.stdout + result.stderr)
    assert result.returncode == 0 and 'INVENTORY_ORDER_TYPES_CONFIGURED' in result.stdout, result.stderr[-3000:]
    print('INVENTORY_ORDER_TYPES_CONFIGURED ' + database, flush=True)
