def migrate(cr, version):
    for table in ('step_cosecha_registry_line', 'step_cosecha_tarja_line'):
        cr.execute(
            f'CREATE TEMP TABLE {table}_report_audit ON COMMIT DROP AS '
            f'SELECT id, write_uid, write_date FROM {table}'
        )
