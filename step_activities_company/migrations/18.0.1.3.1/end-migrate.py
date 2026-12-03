def migrate(cr, version):
    # At this stage optional catalog extensions have restored the field's
    # schema. The partial registry can require a company earlier in the upgrade.
    cr.execute("""
        UPDATE step_temporada AS season
           SET company_id = NULL
          FROM step_activities_shared_seasons AS shared
         WHERE season.id = shared.id AND season.company_id IS NOT NULL
    """)
    cr.execute("DROP TABLE step_activities_shared_seasons")
