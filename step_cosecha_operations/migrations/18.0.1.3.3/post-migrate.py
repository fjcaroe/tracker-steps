def migrate(cr, version):
    for table in ('step_cosecha_registry_line', 'step_cosecha_tarja_line'):
        cr.execute(f'''
            UPDATE {table} AS line
               SET write_uid = audit.write_uid, write_date = audit.write_date
              FROM {table}_report_audit AS audit
             WHERE line.id = audit.id
               AND (line.write_uid, line.write_date) IS DISTINCT FROM (audit.write_uid, audit.write_date)
        ''')
