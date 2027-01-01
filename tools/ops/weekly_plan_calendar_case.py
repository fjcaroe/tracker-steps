"""Run inside an Odoo shell; rehearse the native preview and preserve source IDs."""
import hashlib
import json
from pathlib import Path


def calendar_case(env, folio, output, expected=None, apply=False):
    plan = env['step.management.plan'].search([('name', '=', folio)])
    assert len(plan) == 1 and plan.state in ('draft', 'planned')
    assert plan.budget_id and not plan.production_order_ids
    env.cr.execute('SELECT id FROM step_management_plan WHERE id=%s FOR UPDATE', [plan.id])
    env.cr.execute('SELECT id FROM step_management_operational_budget WHERE id=%s FOR UPDATE', [plan.budget_id.id])
    tasks = plan.line_ids.filtered('generated')
    assert tasks and all(line.state == 'pending' for line in tasks)
    fields = ['id', 'budget_line_id', 'center_id', 'indicator', 'date', 'iso_year', 'iso_week',
              'week_label', 'quantity', 'uom_id', 'state', 'write_date']
    before = tasks.sorted('id').read(fields)
    fingerprint = hashlib.sha256(json.dumps(before, sort_keys=True, default=str).encode()).hexdigest()
    if expected:
        assert expected['before_sha256'] == fingerprint, 'The source plan changed after rehearsal'
        assert expected['plan_id'] == plan.id and expected['budget_id'] == plan.budget_id.id
    else:
        assert any(line.iso_year > 2100 for line in tasks), 'Only the reported invalid calendar is eligible'
    env['step.management.plan.weekly.preview.wizard'].with_context(default_plan_id=plan.id).create({}).action_confirm()
    after = plan.line_ids.filtered('generated').sorted('id').read(fields)
    assert [row['id'] for row in after] == [row['id'] for row in before], 'Original task IDs must be preserved'
    immutable = ['id', 'budget_line_id', 'center_id', 'indicator', 'quantity', 'uom_id', 'state']
    assert [{key: row[key] for key in immutable} for row in before] == [{key: row[key] for key in immutable} for row in after]
    assert not any(plan.line_ids.mapped('calendar_mismatch'))
    assert not plan.production_order_ids, 'Calendar repair must not approve plans or create OPs'
    dates = [{key: row[key] for key in ('id', 'date', 'iso_year', 'iso_week', 'week_label')} for row in after]
    if expected:
        assert dates == expected['corrected_calendar'], 'Apply must reproduce the certified native preview'
    proof = {'plan_id': plan.id, 'budget_id': plan.budget_id.id, 'before_sha256': fingerprint,
             'corrected_calendar': dates, 'preserved_tasks': len(tasks), 'state': plan.state,
             'applied': bool(apply)}
    Path(output).write_text(json.dumps(proof, indent=2, default=str))
    if apply:
        env.cr.commit()
    else:
        env.cr.rollback()
    print('WEEKLY_CALENDAR_CASE_OK ' + json.dumps({'tasks': len(tasks), 'applied': apply}))
