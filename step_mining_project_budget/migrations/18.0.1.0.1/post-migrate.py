def migrate(cr, version):
    # Initial effective date preserves every dated line and the native audit timestamp.
    cr.execute("""
        UPDATE project_project AS project
           SET mining_budget_date = LEAST(
               (project.create_date AT TIME ZONE 'UTC' AT TIME ZONE 'America/Santiago')::date,
               (CURRENT_TIMESTAMP AT TIME ZONE 'America/Santiago')::date,
               project.date_start,
               (SELECT MIN(line.date_start)
                  FROM step_mining_project_budget_line AS line
                 WHERE line.project_id = project.id))
         WHERE project.mining_project AND project.mining_budget_date IS NULL
    """)
