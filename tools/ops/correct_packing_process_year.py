"""T389: apply a reviewed year correction to closed native Packing orders."""
from datetime import date
from decimal import Decimal
import re

from correct_reception_weights import require


def validate_plan(plan):
    require(plan['ticket'] == 389 and plan['database'] == 'CERRO_EL_PLOMO',
            'Unexpected ticket or database')
    require(plan['approval_message'] > 0 and plan['company_id'] > 0, 'Explicit approval required')
    orders = plan['orders']
    require(len(orders) == len({row['id'] for row in orders}) ==
            len({row['name'] for row in orders}) == 8, 'Expected eight distinct reviewed orders')
    for row in orders:
        old = date.fromisoformat(row['previous_date'])
        new = date.fromisoformat(row['approved_date'])
        require(row['id'] > 0 and re.fullmatch(r'OT/\d{4}/\d+', row['name'])
                and new.year == old.year + 1 and (new.month, new.day) == (old.month, old.day),
                'Only the approved year correction is permitted')
    require(date.fromisoformat(plan['date_from']) <= date.fromisoformat(plan['date_to']), 'Invalid season')


def repair(env, plan):
    from lxml import etree
    from odoo.tools import SQL
    from native_business_profile import scoped_business_environment

    validate_plan(plan)
    require(env.cr.dbname == plan['database'] or env.cr.dbname.startswith('MANAGEMENT_QA_CERRO_t389_'),
            'Unexpected destination')
    company = env['res.company'].browse(plan['company_id']).exists()
    require(len(company) == 1 and company.name == plan['company_name'], 'Unexpected company')
    actor = scoped_business_environment(env, company=company)
    actor = actor(context=dict(actor.context, tracking_disable=True, mail_notrack=True,
                              mail_create_nosubscribe=True, mail_notify_force_send=False))
    specs = {row['id']: row for row in plan['orders']}
    ids = sorted(specs)
    model = actor['step.packing.production']
    records = model.browse(ids).exists()
    require(records.ids == ids, 'An approved order is missing')
    records.check_access('write')
    env.cr.execute('SELECT id FROM step_packing_production WHERE id=ANY(%s) ORDER BY id FOR UPDATE NOWAIT', [ids])
    records.invalidate_recordset()

    def fingerprint():
        hashes = {}
        for table in ('step_packing_production', 'stock_picking', 'stock_move', 'stock_move_line',
                      'stock_quant', 'stock_quant_package', 'step_fruit_package_line',
                      'stock_valuation_layer', 'account_move', 'account_move_line', 'mail_mail',
                      'mail_notification'):
            env.cr.execute(SQL(
                """SELECT count(*), md5(COALESCE(string_agg(md5((to_jsonb(row) - CASE
                     WHEN %s AND id=ANY(%s) THEN ARRAY['date','step_previous_process_date','write_uid','write_date']
                     ELSE ARRAY[]::text[] END)::text), '' ORDER BY id), '')) FROM %s row""",
                table == 'step_packing_production', ids, SQL.identifier(table)))
            hashes[table] = env.cr.fetchone()
        return hashes

    def decimal(value):
        return Decimal(str(value)).quantize(Decimal('0.01'))

    updated = 0
    before = fingerprint()
    tags = actor['stock.quant.package']
    for record in records:
        spec = specs[record.id]
        previous = date.fromisoformat(spec['previous_date'])
        approved = date.fromisoformat(spec['approved_date'])
        require(record.name == spec['name'] and record.company_id == company and record.state == 'closed'
                and not record.step_legacy_process_date, 'Reviewed order identity or state changed')
        require(record.input_picking_id.state == record.output_picking_id.state == 'done'
                and record.input_picking_id.date_done.year == record.output_picking_id.date_done.year == approved.year,
                'Native completed transfers do not support the approved year')
        require(decimal(record.step_packing_input_kg) == decimal(spec['input_kg'])
                and decimal(record.step_packing_export_kg) == decimal(spec['export_kg']), 'Reviewed kilos changed')
        if record.date != approved:
            require(record.date == previous and not record.step_previous_process_date,
                    'Date or date history changed since review')
            # Closed OTs are intentionally read-only in the ordinary workflow.
            # Correct precisely the approved header and retain the old native date.
            env.cr.execute('''UPDATE step_packing_production
                SET date=%s, step_previous_process_date=%s, write_uid=%s,
                    write_date=now() AT TIME ZONE 'UTC'
                WHERE id=%s AND company_id=%s AND date=%s AND state='closed'
                    AND step_previous_process_date IS NULL''',
                [approved, previous, actor.uid, record.id, company.id, previous])
            require(env.cr.rowcount == 1, 'Order was changed concurrently')
            record.invalidate_recordset(['date', 'step_previous_process_date'], flush=False)
            record.modified(['date', 'step_previous_process_date'])
            updated += 1
        require(record.step_previous_process_date == previous and record.date == approved,
                'The approved date and native history do not match')
        tags |= record.step_packing_output_tag_ids
    env.flush_all()
    env.invalidate_all()
    require(all(tag.step_packing_date == tag.step_packing_production_id.date for tag in tags),
            'Output tag dates diverge from their native order')
    require(before == fingerprint(), 'Unexpected changes outside the approved order dates')
    menu = actor.ref('step_packing_operations.menu_packing_operations_dashboard')
    require(menu.id in actor['ir.ui.menu']._visible_menu_ids(), 'Dashboard menu unavailable')
    arch = etree.fromstring(model.get_view(view_type='form')['arch'])
    require(arch.xpath("//field[@name='date']") and arch.xpath("//field[@name='step_previous_process_date']"),
            'Native order form is missing dates')
    require(len(records.web_read({'date': {}, 'step_previous_process_date': {}, 'state': {}})) == len(ids),
            'Native form could not read the reviewed orders')
    version = actor['ir.module.module'].sudo().search([('name', '=', 'step_packing_dashboard')])
    require(version.state == 'installed' and version.latest_version == plan['dashboard_version'], 'Unexpected dashboard version')
    dashboard = actor['step.packing.order'].get_dashboard_data(period='custom',
                  date_from=plan['date_from'], date_to=plan['date_to'])
    summary = {}
    for key, field in [('processed_kg', 'step_packing_input_kg'), ('packing_export_kg', 'step_packing_export_kg')]:
        action = dashboard['actions'][key]
        require(action['res_model'] == model._name, 'Unexpected drilldown model')
        selected = model.search(action['domain'])
        kilos = decimal(sum(selected.mapped(field)))
        require(set(ids) <= set(selected.ids) and len(selected) == plan['expected_orders']
                and kilos == decimal(dashboard['kpis'][key]) == decimal(plan['expected_totals'][key]),
                'Dashboard and native summary do not reconcile with approved totals')
        summary[key] = str(kilos)
    return {'database': env.cr.dbname, 'updated_rows': updated, 'already_applied': not updated,
            'orders': ids, 'tags': sorted(tags.ids), 'version': version.latest_version,
            'summary': summary, 'summary_orders': plan['expected_orders'],
            'dates': {str(record.id): str(record.date) for record in records},
            'inventory_and_accounts_unchanged': True, 'native_menu_form': True}


if __name__ == '__main__':
    from guarded_cerro_data_repair import main
    main('correct_packing_process_year', 389)
