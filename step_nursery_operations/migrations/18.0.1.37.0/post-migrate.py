def migrate(cr, version):
    # Assign numbers to existing native sectors of nursery capacity locations.
    cr.execute("""
        WITH numbered AS (
            SELECT child.id, row_number() OVER (PARTITION BY child.location_id ORDER BY child.id) AS number
            FROM stock_location child
            JOIN stock_location parent ON parent.id = child.location_id
            WHERE child.usage = 'internal' AND parent.step_nursery_tray_capacity > 0
              AND child.company_id = parent.company_id
        )
        UPDATE stock_location child SET step_nursery_sector_number = numbered.number
        FROM numbered WHERE child.id = numbered.id AND COALESCE(child.step_nursery_sector_number, 0) = 0
    """)
