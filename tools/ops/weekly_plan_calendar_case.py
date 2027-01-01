"""Run in an isolated Odoo shell; reconcile the calendar to the approved budget."""
import hashlib
import json
from pathlib import Path

from odoo.tools.float_utils import float_compare


def json_value(value):
    return json.loads(json.dumps(value, default=str))


def task_key(task):
    return (task.budget_line_id.id, task.iso_year, task.iso_week)


def calendar_case(env, folio, output, expected=None, apply=False):
    plan = env['step.management.plan'].search([('name', '=', folio)])
    assert len(plan) == 1 and plan.state in ('draft', 'planned')
    assert plan.budget_id and not plan.production_order_ids
    env.cr.execute('SELECT id FROM step_management_plan WHERE id=%s FOR UPDATE', [plan.id])
    env.cr.execute('SELECT id FROM step_management_operational_budget WHERE id=%s FOR UPDATE', [plan.budget_id.id])
    tasks = plan.line_ids.filtered('generated')
    assert tasks and all(line.state == 'pending' for line in tasks)
    assert all(line.iso_year > 2100 for line in tasks), 'Only the reported invalid calendar is eligible'
    fields = ['id', 'budget_line_id', 'center_id', 'indicator', 'date', 'iso_year', 'iso_week',
              'week_label', 'quantity', 'uom_id', 'state', 'notes', 'responsible_id', 'write_date']
    before = json_value(tasks.sorted('id').read(fields))
    fingerprint = hashlib.sha256(json.dumps(before, sort_keys=True).encode()).hexdigest()
    if expected:
        assert expected['before_sha256'] == fingerprint, 'The source plan changed after rehearsal'
        assert expected['plan_id'] == plan.id and expected['budget_id'] == plan.budget_id.id

    # The old calendar had different week boundaries and omitted amount-only
    # tasks. Reconcile against the approved monthly budget, preserving the
    # identity of every existing pending source task.
    commands, season = plan._build_weekly_task_commands()
    source_fingerprint = plan._weekly_task_fingerprint(commands, season)
    if expected:
        assert expected['source_sha256'] == source_fingerprint, 'The approved budget preview changed'
    preview = {(values['budget_line_id'], values['iso_year'], values['iso_week']): values
               for _operation, _zero, values in commands}
    assert len(preview) == len(commands)
    available = set(preview)
    assignments = {}
    unmatched = tasks.browse()
    obsolete = tasks.browse()
    for task in tasks.sorted('id'):
        matches = sorted(key for key in available if key[0] == task.budget_line_id.id and key[2] == task.iso_week)
        if len(matches) == 1:
            key = matches[0]
            assignments[task.id] = key
            available.remove(key)
        else:
            unmatched |= task
    for task in unmatched.sorted('id'):
        candidates = [key for key in available if key[0] == task.budget_line_id.id]
        if not candidates:
            obsolete |= task
            continue
        key = min(candidates, key=lambda value: (abs(value[2] - task.iso_week), value[1], value[2]))
        assignments[task.id] = key
        available.remove(key)
    preserved = {str(task_id): list(key) for task_id, key in assignments.items()}
    if expected:
        assert preserved == expected['preserved_ids'], 'Existing task identity mapping changed'
        assert obsolete.ids == expected['obsolete_ids'], 'Obsolete source tasks changed'

    # Pin matched original IDs to the correct source week before confirming
    # the standard preview. The native method updates the derived values,
    # adds missing tasks and retains the matched records in this transaction.
    for task in tasks - obsolete:
        key = assignments[task.id]
        task.write({'iso_year': key[1], 'iso_week': key[2]})
    # A former week with no matching new source week is retained as a cancelled
    # historical task, excluded from the standard planning report and new OPs.
    obsolete.write({'generated': False})
    env['step.management.plan.weekly.preview.wizard'].with_context(default_plan_id=plan.id).create({}).action_confirm()
    for task in obsolete:
        reason = 'Semana histórica anulada por corrección del calendario de la temporada (T401).'
        task.write({'generated': True, 'state': 'cancelled',
                    'notes': ('%s\n%s' % (task.notes, reason)) if task.notes else reason})
    all_generated = plan.line_ids.filtered('generated')
    result = all_generated.filtered(lambda task: task.state != 'cancelled')
    assert set(tasks.ids) <= set(all_generated.ids), 'Original task IDs must be preserved'
    assert len(result) == len(preview) and len({task_key(task) for task in result}) == len(preview)
    assert set(task_key(task) for task in result) == set(preview)
    after = json_value(all_generated.sorted('id').read(fields))
    after_by_id = {row['id']: row for row in after}
    immutable = ['id', 'budget_line_id', 'center_id', 'indicator', 'uom_id', 'state', 'notes', 'responsible_id']
    obsolete_ids = set(obsolete.ids)
    for row in before:
        revised = after_by_id[row['id']]
        if row['id'] in obsolete_ids:
            assert revised['state'] == 'cancelled'
            assert all(row[key] == revised[key] for key in fields if key not in ('state', 'notes', 'write_date'))
            assert not row['notes'] or row['notes'] in revised['notes']
        else:
            assert {key: row[key] for key in immutable} == {key: revised[key] for key in immutable}
    corrected = []
    for task in result.sorted(key=task_key):
        source = preview[task_key(task)]
        assert task.date == source['date'] and task.center_id.id == source['center_id']
        assert task.indicator == source['indicator'] and task.uom_id.id == source['uom_id']
        assert task.week_label == source['week_label']
        assert float_compare(task.quantity, source['quantity'], precision_rounding=task.uom_id.rounding or 0.01) == 0
        corrected.append({'key': list(task_key(task)), 'date': str(task.date), 'quantity': task.quantity,
                          'amount_clp': task.amount_clp, 'amount_usd': task.amount_usd,
                          'missing_conversion': task.missing_conversion})
    for task in tasks - obsolete:
        assert task_key(task) == assignments[task.id]
    assert not any(result.mapped('calendar_mismatch'))
    assert not plan.production_order_ids, 'Calendar repair must not approve plans or create OPs'
    if expected:
        assert corrected == expected['corrected_rows'], 'Apply must reproduce the certified native preview'
    proof = {'plan_id': plan.id, 'budget_id': plan.budget_id.id, 'before_sha256': fingerprint,
             'source_sha256': source_fingerprint, 'preserved_ids': preserved, 'corrected_rows': corrected,
             'obsolete_ids': obsolete.ids, 'preserved_tasks': len(tasks),
             'created_tasks': len(result) - len(assignments), 'cancelled_tasks': len(obsolete),
             'state': plan.state, 'applied': bool(apply)}
    Path(output).write_text(json.dumps(proof, indent=2))
    if apply:
        env.cr.commit()
    else:
        env.cr.rollback()
    print('WEEKLY_CALENDAR_CASE_OK ' + json.dumps({'tasks': len(result), 'preserved': len(tasks),
                                                  'created': proof['created_tasks'], 'cancelled': proof['cancelled_tasks'], 'applied': apply}))
