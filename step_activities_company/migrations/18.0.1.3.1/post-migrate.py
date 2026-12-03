def migrate(cr, version):
    cr.execute("""
        UPDATE step_temporada AS season
           SET company_id = NULL
          FROM step_activities_shared_seasons AS shared
         WHERE season.id = shared.id AND season.company_id IS NOT NULL
    """)
