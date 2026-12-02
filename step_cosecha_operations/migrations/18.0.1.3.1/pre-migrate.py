def migrate(cr, version):
    # The first computation of a stored field can stamp the record as edited.
    cr.execute('''
        CREATE TEMP TABLE harvest_weight_write_audit ON COMMIT DROP AS
        SELECT id, write_uid, write_date FROM step_cosecha_registry
    ''')
