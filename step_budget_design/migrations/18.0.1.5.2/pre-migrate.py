"""Keep the provenance of tasks while new stored budget values recompute."""


def migrate(cr, version):
    cr.execute("""
        CREATE TEMP TABLE step_budget_design_t401_task_audit
        ON COMMIT PRESERVE ROWS AS
        SELECT id, write_uid, write_date
        FROM step_management_plan_line
    """)
