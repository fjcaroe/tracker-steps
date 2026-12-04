def migrate(cr, version):
    cr.execute('''
        UPDATE step_cosecha_registry AS harvest
           SET write_uid = audit.write_uid, write_date = audit.write_date
          FROM harvest_machinery_write_audit AS audit
         WHERE harvest.id = audit.id
           AND (harvest.write_uid, harvest.write_date)
               IS DISTINCT FROM (audit.write_uid, audit.write_date)
    ''')
