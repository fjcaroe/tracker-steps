def migrate(cr, version):
    # Initializing the stored reporting fields must preserve the OT's audit trail.
    cr.execute('''
        CREATE TEMP TABLE harvest_usd_write_audit ON COMMIT DROP AS
        SELECT id, write_uid, write_date FROM step_cosecha_registry
    ''')
