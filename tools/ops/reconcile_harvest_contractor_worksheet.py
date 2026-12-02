"""Reconcile a draft contractor worksheet against a reviewed private plan."""
import json
import re

from native_business_profile import scoped_existing_user_environment


def require(condition, message):
    if not condition:
        raise ValueError(message)


def snapshot(env, registry_id):
    env.flush_all()
    env.cr.execute(
        'SELECT to_jsonb(r)::text FROM step_cosecha_registry r WHERE id = %s',
        [registry_id],
    )
    row = env.cr.fetchone()
    require(row, 'The reviewed worksheet is missing')
    header = json.loads(row[0])
    env.cr.execute("""
        SELECT to_jsonb(l)::text FROM step_cosecha_tarja_line l
        WHERE registry_id = %s ORDER BY id
    """, [registry_id])
    return header, [json.loads(item[0]) for item in env.cr.fetchall()]


def repair(env, plan):
    """Return an audited result. The caller owns commit, rollback and backup."""
    require(plan['ticket'] == 261 and plan['database'] == 'CERRO_EL_PLOMO',
            'Wrong source ticket or destination')
    require(plan['attachment'] == 3677 and re.fullmatch(r'[0-9a-f]{64}', plan['source_sha256']),
            'The reviewed source workbook is required')
    require(env.cr.dbname == plan['database'] or
            env.cr.dbname.startswith('MANAGEMENT_QA_CERRO_t261_'), 'Outside approved environment')
    original = plan['header_before']
    expected = {item['id']: item for item in plan['keep']}
    workers = {item['employee_id'] for item in expected.values()}
    require(expected and len(expected) == len(workers) == len(plan['keep']),
            'The plan must contain one line per worker')
    require(all(item['quantity'] >= 0 and item['hrs'] >= 0 for item in expected.values())
            and sum(item['quantity'] for item in expected.values()) == plan['source_total'],
            'The reviewed quantities and hours must reconcile')
    require(all(item['uom_id'] == original['product_uom_id'] for item in expected.values()),
            'The worksheet unit is required')

    env.cr.execute('SELECT id FROM step_cosecha_registry WHERE id = %s FOR UPDATE NOWAIT',
                   [original['id']])
    env.cr.execute("""
        SELECT id FROM step_cosecha_tarja_line WHERE registry_id = %s
        ORDER BY id FOR UPDATE NOWAIT
    """, [original['id']])
    before_header, before = snapshot(env, original['id'])
    protected = ('id', 'name', 'date', 'company_id', 'salary_id_contrac', 'state',
                 'type_tarea', 'tarja_kg', 'tarja_cajas', 'product_uom_id', 'pricelist_id')
    require(all(before_header[key] == original[key] for key in protected),
            'The worksheet no longer matches the reviewed header')
    require(before_header['state'] == 'in' and before_header['type_tarea'] == 'contratista'
            and not any(before_header[key] for key in ('invoice_id', 'purchase_id',
                        'reception_picking_id', 'cos_recibida')), 'The worksheet has downstream effects')

    actor = scoped_existing_user_environment(
        env, plan['user_id'], env['res.company'].browse(original['company_id']),
    )
    record = actor['step.cosecha.registry'].browse(original['id'])
    record.check_access('write')
    require(not record.tarja_registry_line and set(record.salary_id_contrac.contract_line.employee_id.ids) == workers,
            'The crew or harvest deliveries changed')

    def matches(lines):
        return len(lines) == len(expected) and all(
            row['id'] in expected and
            all(row[key] == value for key, value in expected[row['id']].items())
            for row in lines
        )

    removed = updated = 0
    if not matches(before):
        require(before_header == original, 'Concurrent worksheet edits require a fresh reconciliation')
        require(not any(row.pop('harvest_bonus', 0) for row in before),
                'A contractor bonus was recorded after the plan was reviewed')
        require(before == plan['lines_before'], 'Concurrent line edits require a fresh reconciliation')
        require({row['employee_id'] for row in before} == workers and
                set(expected).issubset({row['id'] for row in before}),
                'The plan does not cover the observed worker identities')
        keep = record.registry_tarja_line.filtered(lambda line: line.id in expected)
        require(set(keep.ids) == set(expected), 'Unable to access all reviewed lines')
        env.cr.execute("""
            SELECT 1 FROM pg_constraint
            WHERE contype = 'f' AND confrelid = 'step_cosecha_tarja_line'::regclass
        """)
        require(not env.cr.fetchone(), 'Other records reference contractor lines')
        duplicates = record.registry_tarja_line - keep
        removed = len(duplicates)
        duplicates.unlink()
        for line in keep:
            require(line.employee_id.id == expected[line.id]['employee_id'],
                    'A reviewed line changed employee')
            changes = {key: expected[line.id][key] for key in ('quantity', 'hrs')
                       if line[key] != expected[line.id][key]}
            if line.uom_id.id != expected[line.id]['uom_id']:
                changes['uom_id'] = expected[line.id]['uom_id']
            if changes:
                line.write(changes)
                updated += 1

    header, result = snapshot(env, record.id)
    allowed = {'write_date', 'write_uid', 'total_kilos', 'total_boxes'}
    require({k: v for k, v in header.items() if k not in allowed} ==
            {k: v for k, v in before_header.items() if k not in allowed},
            'The worksheet header changed outside the native computed totals')
    require(matches(result), 'The resulting worker rows differ from the approved plan')
    record._check_harvest_contractor_workers()
    action = actor.ref('step_cosecha.action_step_cosecha_registry_contra')
    require(action.res_model == record._name and actor.ref('step_cosecha.menu_step_cosecha_registry').action == action,
            'The native contractor menu is unavailable')
    view = actor.ref('step_cosecha.view_step_cosecha_registry_form')
    require('harvest_total_cost' in record.get_view(view.id, 'form')['arch'],
            'The verified contractor form is unavailable')
    readback = record.web_read({
        'state': {}, 'tarja_cajas': {}, 'tarja_kg': {},
        'registry_tarja_line': {'fields': {'quantity': {}, 'hrs': {}, 'harvest_total_cost': {}}},
    })[0]
    require(len(readback['registry_tarja_line']) == len(workers), 'The native form differs from the database')
    return {'workers': len(workers), 'quantity': sum(row['quantity'] for row in result),
            'recorded_hours': sum(row['hrs'] for row in result), 'removed': removed, 'updated': updated,
            'native_form': True, 'state': record.state, 'draft_proforma_created': False}
