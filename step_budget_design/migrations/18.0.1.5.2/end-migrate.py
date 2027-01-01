"""Restore the audit metadata of preexisting tasks after the upgrade."""

from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    env.flush_all()
    cr.execute("""
        UPDATE step_management_plan_line AS task
           SET write_uid = original.write_uid,
               write_date = original.write_date
          FROM step_budget_design_t401_task_audit AS original
         WHERE task.id = original.id
           AND (task.write_uid, task.write_date)
               IS DISTINCT FROM (original.write_uid, original.write_date)
    """)
    env['step.management.plan.line'].invalidate_model(['write_uid', 'write_date'])
    cr.execute('DROP TABLE step_budget_design_t401_task_audit')
