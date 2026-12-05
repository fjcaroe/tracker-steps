def migrate(cr, version):
    if not version:
        return
    # Reuse the established size where every cycle for this physical tray agrees.
    cr.execute("""
        UPDATE product_product AS tray
           SET step_nursery_tray_cells = sizes.cells
          FROM (SELECT tray_id, min(cells_per_tray) AS cells
                FROM step_nursery_cycle
                GROUP BY tray_id
                HAVING min(cells_per_tray) = max(cells_per_tray)
                   AND min(cells_per_tray) > 0) AS sizes
         WHERE tray.id = sizes.tray_id
           AND tray.step_nursery_returnable_tray
           AND coalesce(tray.step_nursery_tray_cells, 0) = 0
    """)
