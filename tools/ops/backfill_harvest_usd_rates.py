"""Load missing official USD observations for a reviewed harvest period.

Run in the Odoo shell with OBSERVATIONS mapping local operation days to
(publication day, CLP per USD). PREVIEW rolls back after verifying the writes.
For a live commit, EXPECTED must be the additions verified on the copied database.
"""
from datetime import datetime, time, timedelta, timezone
from decimal import Decimal
import json
from zoneinfo import ZoneInfo

from odoo import fields


def run():
    chile = ZoneInfo('America/Santiago')
    observations = {
        fields.Date.to_date(day): (fields.Date.to_date(effective), Decimal(clp))
        for day, (effective, clp) in OBSERVATIONS.items()
    }
    assert observations and all(
        day - timedelta(days=6) <= effective <= day and clp.is_finite() and clp > 0
        for day, (effective, clp) in observations.items()
    )
    first, last = min(observations), max(observations)
    assert (last - first).days <= 7, 'Use the reviewed period, at most eight days'
    start, end = (
        datetime.combine(day, time.min, tzinfo=chile).astimezone(timezone.utc).replace(tzinfo=None)
        for day in (first, last + timedelta(days=1))
    )
    orders = env['step.cosecha.registry'].search([
        ('date', '>=', start), ('date', '<', end), ('company_id.currency_id.name', '=', 'CLP'),
    ])
    rates = env['res.currency.rate']
    usd = env.ref('base.USD')
    reviewed = {}
    additions = {}
    for order in orders:
        day = order.date.replace(tzinfo=timezone.utc).astimezone(chile).date()
        if day not in observations:
            continue
        root = order.company_id.root_id
        effective, clp = observations[day]
        reviewed[order.id] = effective
        key = (root.id, effective)
        existing = rates.search_count([
            ('currency_id', '=', usd.id), ('company_id', 'in', [False, root.id]),
            ('name', '=', effective),
        ], limit=1)
        if not existing:
            assert key not in additions or additions[key] == clp
            additions[key] = clp

    plan = [[root, effective.isoformat(), str(clp)] for (root, effective), clp in sorted(additions.items())]
    if not PREVIEW:
        assert plan == EXPECTED, 'Native rates or qualifying orders changed after rehearsal'
    audit = []
    if additions:
        affected = orders.search([
            ('company_id', 'child_of', sorted({root for root, _day in additions})),
            ('date', '>=', fields.Datetime.to_datetime(min(day for _root, day in additions))),
        ])
        affected.flush_recordset(['write_uid', 'write_date'])
        env.cr.execute(
            'SELECT id, write_uid, write_date FROM step_cosecha_registry WHERE id = ANY(%s)',
            [affected.ids],
        )
        audit = env.cr.fetchall()
    new_rates = rates.create([
        {'currency_id': usd.id, 'company_id': root, 'name': effective, 'rate': float(Decimal(1) / clp)}
        for (root, effective), clp in additions.items()
    ])
    env.flush_all()
    if audit:
        ids, authors, dates = map(list, zip(*audit))
        env.cr.execute('''
            UPDATE step_cosecha_registry AS harvest
               SET write_uid = original.author, write_date = original.stamp
              FROM unnest(%s::integer[], %s::integer[], %s::timestamp[]) AS original(id, author, stamp)
             WHERE harvest.id = original.id AND (harvest.write_uid, harvest.write_date)
                   IS DISTINCT FROM (original.author, original.stamp)
        ''', [ids, authors, dates])
        affected.invalidate_recordset(['write_uid', 'write_date'], flush=False)
    for order in orders.browse(sorted(reviewed)):
        assert order.harvest_usd_rate_date and order.harvest_usd_rate_date >= reviewed[order.id]
        assert usd.compare_amounts(
            order.harvest_cost_usd, usd.round(order.harvest_cost_base / order.harvest_usd_rate),
        ) == 0
    if PREVIEW:
        env.cr.rollback()
    else:
        env.cr.commit()
    print('HARVEST_USD_RATES_OK ' + json.dumps({
        'database': env.cr.dbname, 'preview': PREVIEW, 'orders': len(reviewed),
        'plan': plan, 'inserted_ids': new_rates.ids if not PREVIEW else [],
    }), flush=True)


try:
    run()
except Exception:
    env.cr.rollback()
    raise
