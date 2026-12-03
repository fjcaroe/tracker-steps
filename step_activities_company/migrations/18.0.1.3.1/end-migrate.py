def migrate(cr, version):
    cr.execute("SELECT EXISTS (SELECT 1 FROM step_activities_shared_seasons)")
    if cr.fetchone()[0]:
        # Existing shared rows prove the source column was nullable.
        # Undo the temporary requirement before restoring their scope.
        cr.execute("ALTER TABLE step_temporada ALTER COLUMN company_id DROP NOT NULL")
        cr.execute("""
            UPDATE step_temporada AS season
               SET company_id = NULL
              FROM step_activities_shared_seasons AS shared
             WHERE season.id = shared.id AND season.company_id IS NOT NULL
        """)
    cr.execute("DROP TABLE step_activities_shared_seasons")
