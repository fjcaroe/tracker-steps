"""T265: correct planned dates on reviewed, completed packed-fruit receipts."""
from datetime import date, datetime, time
from decimal import Decimal
import re
from zoneinfo import ZoneInfo


def validate_plan(plan):
    from correct_reception_weights import require

    require(plan['ticket'] == 265 and plan['database'] == 'CERRO_EL_PLOMO',
            'Unexpected ticket or source database')
    require(plan['attachment'] == 3687 and re.fullmatch(r'[0-9a-f]{64}', plan['source_sha256']),
            'A reviewed image identity is required')
    rows = plan['receipts']
    require(len(rows) == len({row['id'] for row in rows}) ==
            len({row['name'] for row in rows}) == 15, 'Expected fifteen distinct receipts')
    require(all(re.fullmatch(r'PSJ/IN/[0-9]+', row['name']) and
                date.fromisoformat(row['planned_day']) < datetime.fromisoformat(row['old_planned']).date()
                for row in rows), 'Invalid reviewed dates or folios')


def repair(env, plan):
    from lxml import etree
    from odoo import Command, fields
    from odoo.addons.step_producer_advances.claims import lock_companies
    from odoo.tools import SQL
    from correct_reception_weights import require
    from native_business_profile import scoped_existing_user_environment

    validate_plan(plan)
    private_copy = env.cr.dbname.startswith('MANAGEMENT_QA_CERRO_t265_')
    require(private_copy or env.cr.dbname == plan['database'], 'Unexpected destination')
    company = env['res.company'].browse(plan['company_id']).exists()
    require(len(company) == 1 and company.name == plan['company_name'], 'Unexpected company')
    actor = scoped_existing_user_environment(env, plan['user_id'], company)
    actor = actor(context=dict(actor.context, tz='America/Santiago', tracking_disable=True, mail_notrack=True,
                              mail_create_nosubscribe=True, mail_notify_force_send=False))
    model = actor['stock.picking']
    ids = sorted(row['id'] for row in plan['receipts'])
    receipts = model.browse(ids).exists()
    receipts.check_access('write')
    require(receipts.ids == ids, 'An approved receipt is missing')
    lock_companies(company)
    env.cr.execute('SELECT id FROM stock_picking WHERE id = ANY(%s) ORDER BY id FOR UPDATE NOWAIT', [ids])
    receipts.invalidate_recordset()
    zone = ZoneInfo('America/Santiago')

    def fingerprint():
        hashes = {}
        tables = ('stock_picking', 'stock_move', 'stock_move_line', 'stock_quant',
                  'stock_quant_package', 'step_packing_picking_tag_line', 'step_fruit_package_line',
                  'stock_valuation_layer', 'account_move', 'account_move_line',
                  'purchase_order', 'purchase_order_line', 'mail_mail', 'mail_notification')
        for table in tables:
            env.cr.execute(SQL(
                '''SELECT count(*), md5(COALESCE(string_agg(md5((
                       to_jsonb(row) - CASE WHEN %s AND id = ANY(%s)
                       THEN ARRAY['scheduled_date'] ELSE ARRAY[]::text[] END
                     )::text), '' ORDER BY id), '')) FROM %s row''',
                table == 'stock_picking', ids, SQL.identifier(table),
            ))
            hashes[table] = env.cr.fetchone()
        return hashes

    before = fingerprint()
    updated = 0
    for spec in plan['receipts']:
        receipt = receipts.browse(spec['id'])
        day = date.fromisoformat(spec['planned_day'])
        scheduled = datetime.combine(day, time.min, zone).astimezone(ZoneInfo('UTC')).replace(tzinfo=None)
        require(receipt.name == spec['name'] and receipt.company_id == company
                and receipt.origin == spec['origin'] and receipt.step_fruit_guide_date == day
                and fields.Datetime.to_string(receipt.date_done) == spec['actual']
                and receipt.state == 'done' and receipt.picking_type_code == 'incoming'
                and receipt.step_fruit_reception_kind == 'packed', 'Reviewed receipt identity or state changed')
        if receipt.scheduled_date != scheduled:
            require(fields.Datetime.to_string(receipt.scheduled_date) == spec['old_planned'],
                    'Scheduled date was edited after review')
            # The native inverse intentionally refuses completed pickings and
            # normally propagates a new date to moves. Correct the header alone.
            env.cr.execute('UPDATE stock_picking SET scheduled_date = %s WHERE id = %s AND scheduled_date = %s',
                           [scheduled, receipt.id, receipt.scheduled_date])
            require(env.cr.rowcount == 1, 'Receipt was changed concurrently')
            updated += 1

    receipts.invalidate_recordset(['scheduled_date'], flush=False)
    require(all(fields.Datetime.context_timestamp(receipt, receipt.scheduled_date).date()
                == receipt.step_fruit_guide_date for receipt in receipts), 'Local date verification failed')
    visible = actor['ir.ui.menu']._visible_menu_ids()
    menu = actor.ref('step_packing_operations.menu_packing_reception_packed')
    prepare_menu = actor.ref('step_producer_advances.menu_advance_prepare')
    require(menu.id in visible and prepare_menu.id in visible, 'Native menus are unavailable')
    form = receipts.get_view(view_type='form')['arch']
    require(etree.fromstring(form).xpath("//field[@name='scheduled_date']"), 'Reception form lost scheduled date')
    require(len(receipts.web_read({'scheduled_date': {}, 'date_done': {}, 'state': {}})) == len(ids),
            'Receipt form did not read all reviewed transfers')

    wizard_model = actor['step.producer.advance.prepare']
    require('action_prepare' in wizard_model.get_view(view_type='form')['arch'], 'Advance form unavailable')
    values = {'company_id': company.id, 'species_ids': [Command.set([plan['species_id']])],
              'basis': 'packed_received', 'date_from': '2026-11-23', 'date_to': '2026-11-29',
              'proforma_date': '2026-11-30', 'net_due': '2026-12-02', 'vat_due': '2026-12-18',
              'pricelist_id': plan['pricelist_id']}
    class RollBackWizard(Exception):
        pass

    try:
        with env.cr.savepoint():
            # A virtual wizard would turn the selected species into NewId
            # placeholders, which do not pass the native identity comparison.
            wizard = wizard_model.create(values)
            selected = wizard._receipt_sources()
            weekend_start = date(2026, 11, 30)
            expected = {row['id'] for row in plan['receipts']
                        if date.fromisoformat(row['planned_day']) < weekend_start}
            require(len(expected) == 12 and set(selected.ids) == expected,
                    'The selected week differs from the reviewed cohort')
            source_rows = wizard._source_rows()
            wanted_kg = Decimal('17100.42')
            kilos = sum(Decimal(str(row['quantity'])) for row in source_rows).quantize(Decimal('0.01'))
            require(kilos == wanted_kg, 'The kilograms differ from the reviewed total')
            wizard._price_rows(source_rows)

            if private_copy:
                orders = actor['purchase.order']
                domain = [('company_id', '=', company.id), ('step_advance_proforma', '=', True)]
                old = orders.search(domain)
                action = wizard.action_prepare()
                drafts = orders.search(domain) - old
                lines = drafts.order_line.filtered(lambda line: not line.display_type)
                require(action['res_model'] == 'purchase.order' and len(drafts) == 4
                        and set(drafts.mapped('step_fruit_state')) == {'draft'}
                        and not drafts.invoice_ids and not drafts.picking_ids,
                        'Advance rehearsal did not produce four unposted native drafts')
                require(lines.product_uom == actor.ref('uom.product_uom_kgm')
                        and Decimal(str(sum(lines.mapped('product_qty')))).quantize(Decimal('0.01')) == wanted_kg,
                        'Drafts did not use the agreed total kilograms')
                wizard.action_prepare()
                require(orders.search(domain) - old == drafts, 'A retry duplicated draft proformas')
            raise RollBackWizard
    except RollBackWizard:
        if private_copy:
            print('T265_ADVANCE_FORM_OK: four drafts; 17100.42 kg; duplicate-free retry; rolled back')

    require(before == fingerprint(), 'Unexpected changes outside the reviewed scheduled dates')
    version = actor['ir.module.module'].sudo().search([('name', '=', 'step_producer_advances')])
    require(version.state == 'installed', 'Advance module is not installed')
    return {'database': env.cr.dbname, 'receipts': receipts.ids,
            'tags': selected.fruit_tag_line_ids.package_id.ids, 'missing_receipts': [],
            'updated_rows': updated, 'already_applied': not updated,
            'cohort': sorted(selected.ids), 'kilograms': str(kilos), 'module_version': version.latest_version,
            'native_menu_form': True, 'business_data_preserved': True}


if __name__ == '__main__':
    from guarded_cerro_data_repair import main

    main('correct_packed_receipt_dates', 265)
