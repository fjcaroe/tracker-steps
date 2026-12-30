"""T393: correct the approved receipt-header dates of a posted E-to-C conversion."""
from datetime import date, datetime, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

from correct_reception_weights import require


def approved_timestamp(value, day, local_zone):
    original = datetime.fromisoformat(value).replace(tzinfo=timezone.utc).astimezone(local_zone)
    return original.replace(year=day.year, month=day.month, day=day.day).astimezone(timezone.utc).replace(tzinfo=None)


def validate_plan(plan):
    require(plan['ticket'] == 393 and plan['database'] == 'CERRO_EL_PLOMO',
            'Unexpected ticket or database')
    require(plan['approval_message'] > 0 and plan['company_id'] > 0
            and plan['receipt_id'] > 0 and plan['source_id'] > 0 and plan['receipt_id'] != plan['source_id'],
            'Explicit approved receipt and source required')
    require(plan['receipt_name'] and plan['source_name'] and plan['guide'], 'Receipt and guide required')
    require(len(plan['tag_ids']) == len(set(plan['tag_ids'])) == len(set(plan['source_tag_ids'])) > 0
            and len(plan['source_tag_ids']) == len(plan['tag_ids']), 'Distinct source and conversion tags required')
    require(Decimal(str(plan['kilos'])) > 0, 'Positive reviewed kilos required')
    day = date.fromisoformat(plan['approved_date'])
    zone = ZoneInfo(plan['timezone'])
    for original, previous in (('original_scheduled', 'previous_scheduled'), ('original_effective', 'previous_effective')):
        approved_timestamp(plan[original], day, zone)
        require(datetime.fromisoformat(plan[previous]).tzinfo is None, 'Expected native UTC timestamp')


def repair(env, plan):
    from lxml import etree
    from markupsafe import Markup
    from odoo import Command, fields
    from odoo.tools import SQL
    from odoo.addons.step_packing_producer_change.models.packed_to_process import _CONVERT
    from native_business_profile import scoped_existing_user_environment

    validate_plan(plan)
    require(env.cr.dbname == plan['database'] or env.cr.dbname.startswith('MANAGEMENT_QA_CERRO_t393_'),
            'Unexpected destination')
    company = env['res.company'].browse(plan['company_id']).exists()
    require(len(company) == 1 and company.name == plan['company_name'], 'Unexpected company')
    profile = (company.user_ids & env.ref('stock.group_stock_manager').users).filtered(
        lambda user: user.id != 1 and user.active and not user.share
        and (user._step_application_levels() or {'packing': 2}).get('packing', 0) >= 2)
    require(bool(profile), 'An existing Packing manager is required')
    actor = scoped_existing_user_environment(env, profile[:1].id, company)
    actor = actor(context=dict(actor.context, tz=plan['timezone'], tracking_disable=True, mail_notrack=True,
                              mail_create_nosubscribe=True, mail_notify_force_send=False))
    picking = actor['stock.picking'].browse(plan['receipt_id']).exists()
    origin = actor['stock.picking'].browse(plan['source_id']).exists()
    require(len(picking) == len(origin) == 1, 'Reviewed native receipts are missing')
    env.cr.execute('SELECT id FROM stock_picking WHERE id=ANY(%s) ORDER BY id FOR UPDATE NOWAIT',
                   [sorted([picking.id, origin.id])])
    env.invalidate_all()
    require(picking.name == plan['receipt_name'] and origin.name == plan['source_name']
            and picking.company_id == origin.company_id == company and picking.state == origin.state == 'done'
            and picking.step_fruit_reception_kind == 'process' and origin.step_fruit_reception_kind == 'packed'
            and picking.step_packed_conversion_of_id == origin
            and picking.fruit_guide_number == origin.fruit_guide_number == plan['guide'],
            'The approved conversion receipt identity changed')
    require(str(origin.scheduled_date) == plan['original_scheduled']
            and str(origin.date_done) == plan['original_effective'], 'The original receipt dates changed')
    tags = picking.fruit_tag_line_ids.package_id
    sources = tags.step_tag_line_ids.source_package_id
    require(sorted(tags.ids) == sorted(plan['tag_ids']) and sorted(sources.ids) == sorted(plan['source_tag_ids'])
            and not (sources - origin.fruit_tag_line_ids.package_id), 'The converted source tags changed')
    kilos = Decimal(str(sum(picking.fruit_tag_line_ids.mapped('kilos')))).quantize(Decimal('0.01'))
    require(kilos == Decimal(str(plan['kilos'])).quantize(Decimal('0.01')), 'The reviewed kilos changed')

    day = date.fromisoformat(plan['approved_date'])
    zone = ZoneInfo(plan['timezone'])
    scheduled = approved_timestamp(plan['original_scheduled'], day, zone)
    effective = approved_timestamp(plan['original_effective'], day, zone)
    prior = (datetime.fromisoformat(plan['previous_scheduled']), datetime.fromisoformat(plan['previous_effective']))
    expected = (scheduled, effective)

    def fingerprint():
        hashes = {}
        for table in ('stock_picking', 'stock_move', 'stock_move_line', 'stock_quant', 'stock_lot',
                      'stock_quant_package', 'step_fruit_package_line', 'step_packing_picking_tag_line',
                      'stock_valuation_layer', 'purchase_order', 'purchase_order_line',
                      'account_move', 'account_move_line', 'mail_mail', 'mail_notification'):
            env.cr.execute(SQL("""
                SELECT count(*), md5(COALESCE(string_agg(md5((to_jsonb(row) -
                    CASE WHEN %s AND id=%s THEN ARRAY['scheduled_date','date_done','write_uid','write_date']
                         ELSE ARRAY[]::text[] END)::text), '' ORDER BY id), '')) FROM %s row
            """, table == 'stock_picking', picking.id, SQL.identifier(table)))
            hashes[table] = env.cr.fetchone()
        return hashes

    before = fingerprint()
    updated = 0
    if (picking.scheduled_date, picking.date_done) != expected:
        require((picking.scheduled_date, picking.date_done) == prior, 'The conversion header changed since review')
        picking.with_context(_packed_conversion=_CONVERT)._step_set_conversion_receipt_dates(scheduled, effective)
        body = Markup('<p>%s</p><p>%s</p>') % (
            'T393 revisión 2. Corrección autorizada de las fechas del ingreso convertido.',
            'Fecha prevista UTC: %s → %s. Fecha efectiva UTC: %s → %s.' % (prior[0], scheduled, prior[1], effective))
        note = actor['mail.message'].create({'model': picking._name, 'res_id': picking.id,
            'message_type': 'comment', 'subtype_id': actor.ref('mail.mt_note').id,
            'author_id': actor.user.partner_id.id, 'body': body, 'partner_ids': [Command.clear()]})
        require(not note.partner_ids and not note.notification_ids and not note.mail_ids, 'Unexpected notification')
        updated = 1
    env.flush_all()
    env.invalidate_all()
    require((picking.scheduled_date, picking.date_done) == expected, 'Header dates differ')
    require(fields.Datetime.context_timestamp(picking, picking.scheduled_date).date() == day
            and fields.Datetime.context_timestamp(picking, picking.date_done).date() == day, 'Local date differs')
    require(before == fingerprint(), 'Business records outside the approved dates changed')

    menu = actor.ref('step_packing_operations.menu_packing_reception_process')
    dashboard_menu = actor.ref('step_packing_operations.menu_packing_operations_dashboard')
    visible = actor['ir.ui.menu']._visible_menu_ids()
    require(menu.id in visible and dashboard_menu.id in visible, 'Native Packing menus unavailable')
    arch = etree.fromstring(picking.get_view(view_type='form')['arch'])
    require(all(arch.xpath(f'//field[@name="{name}"]') for name in ('scheduled_date','date_done','step_packed_conversion_of_id')),
            'Receipt form lacks native date or conversion fields')
    panel = actor['step.packing.order']
    data = panel.get_dashboard_data('custom', date_from=str(day), date_to=str(day), species_id=origin.fruit_species_id.id)
    require(set(tags.ids).issubset(set(data['actions']['received_kg']['domain'][0][2])),
            'Converted tags are absent from the approved date in the raw fruit dashboard')
    source_day = fields.Datetime.context_timestamp(origin, origin.date_done).date()
    source_data = panel.get_dashboard_data('custom', date_from=str(source_day), date_to=str(source_day),
                                           species_id=origin.fruit_species_id.id)
    require(not (set(sources.ids) & set(source_data['actions']['received_export_kg']['domain'][0][2])),
            'Converted packed tags are still counted as packed receipts')

    return {'database': env.cr.dbname, 'receipt_id': picking.id, 'source_id': origin.id,
            'tags': sorted(tags.ids), 'sources': sorted(sources.ids), 'kilos': str(kilos),
            'scheduled_date': str(picking.scheduled_date), 'date_done': str(picking.date_done),
            'approved_local_date': str(day), 'original_dates_preserved': True,
            'inventory_and_purchases_unchanged': True, 'native_menu_form': True,
            'panel_conversion_correct': True, 'updated_rows': updated, 'already_applied': not bool(updated)}


if __name__ == '__main__':
    from guarded_cerro_data_repair import main
    main('correct_packed_conversion_dates', 393)
