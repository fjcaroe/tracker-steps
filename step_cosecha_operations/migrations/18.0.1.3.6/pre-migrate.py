def migrate(cr, version):
    cr.execute('''
        CREATE TEMP TABLE harvest_machinery_write_audit ON COMMIT DROP AS
        SELECT id, write_uid, write_date FROM step_cosecha_registry
    ''')
