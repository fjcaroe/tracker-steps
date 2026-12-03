def migrate(cr, version):
    # A shared season has no single company. Keep that legacy value when the
    # native field's default is applied during a partial module upgrade.
    cr.execute("""
        CREATE TEMP TABLE step_activities_shared_seasons ON COMMIT PRESERVE ROWS AS
        SELECT id FROM step_temporada WHERE company_id IS NULL
    """)
