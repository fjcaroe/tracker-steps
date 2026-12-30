"""Link historical C divisions using their validated native repalletization."""


def migrate(cr, version):
    cr.execute("""
        WITH divisions AS (
            SELECT repack.id, min(line.source_package_id) AS source_id
              FROM step_packing_repack repack
              JOIN step_packing_repack_line line ON line.repack_id = repack.id
              JOIN stock_quant_package source ON source.id = line.source_package_id
              JOIN stock_quant_package target ON target.id = line.target_package_id
              LEFT JOIN stock_picking source_receipt ON source_receipt.id = source.step_process_reception_id
              LEFT JOIN stock_picking target_receipt ON target_receipt.id = target.step_process_reception_id
             WHERE repack.state = 'done'
             GROUP BY repack.id
            HAVING count(DISTINCT source.id) = 1
               AND count(DISTINCT target.id) = 2
               AND bool_and(source.step_tag_kind = 'C' AND target.step_tag_kind = 'C'
                            AND coalesce(source.company_id, source_receipt.company_id) = repack.company_id
                            AND coalesce(target.company_id, target_receipt.company_id) = repack.company_id)
               AND count(DISTINCT CASE WHEN target.name = source.name || '-1' THEN target.id END) = 1
               AND count(DISTINCT CASE WHEN target.name = source.name || '-2' THEN target.id END) = 1
        ), edges AS (
            SELECT DISTINCT line.target_package_id AS child_id, divisions.source_id
              FROM divisions
              JOIN step_packing_repack_line line ON line.repack_id = divisions.id
              JOIN step_fruit_package_line detail ON detail.package_id = line.target_package_id
                 AND detail.source_package_id = divisions.source_id
        )
        UPDATE stock_quant_package child
           SET step_stock_split_parent_id = edge.source_id
          FROM edges edge
         WHERE child.id = edge.child_id AND child.step_stock_split_parent_id IS NULL
    """)
