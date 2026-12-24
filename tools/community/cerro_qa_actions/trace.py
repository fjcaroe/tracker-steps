"""Links owned by archived providers are still authoritative for stock changes."""
from odoo import _
from odoo.exceptions import UserError


def require_unused(wizard, tags):
    if not tags:
        raise UserError(_('Seleccione tarjas con stock original.'))
    wizard.env.flush_all()
    wizard.env.cr.execute("""
        WITH selected AS (
            SELECT id FROM stock_quant_package WHERE id=ANY(%s)
        ), linked AS (
            SELECT stock_quant_package_id FROM step_packing_input_tag_rel
            UNION ALL SELECT stock_quant_package_id FROM step_packing_output_tag_rel
            UNION ALL SELECT source_package_id FROM step_packing_repack_line
            UNION ALL SELECT target_package_id FROM step_packing_repack_line
            UNION ALL SELECT source_package_id FROM step_fruit_package_line
            UNION ALL SELECT step_interplant_origin_tag_id FROM stock_quant_package
            UNION ALL SELECT stock_quant_package_id FROM step_dispatch_guide_stock_quant_package_rel
            UNION ALL SELECT stock_quant_package_id FROM step_dispatch_guide_load_tag_rel
            UNION ALL SELECT stock_quant_package_id FROM account_move_stock_quant_package_rel
            UNION ALL SELECT stock_quant_package_id FROM step_export_export_stock_quant_package_rel
            UNION ALL SELECT stock_quant_package_id FROM step_export_packing_list_stock_quant_package_rel
            UNION ALL SELECT stock_quant_package_id FROM step_packing_reserved_package_rel
            UNION ALL SELECT stock_quant_package_id FROM step_tag_bl_shipment_rel
            UNION ALL SELECT stock_quant_package_id FROM step_tag_dus_shipment_rel
            UNION ALL SELECT package_id FROM step_fruit_proforma_tag_rel rel JOIN purchase_order po
                ON po.id=rel.order_id WHERE po.step_fruit_state IS DISTINCT FROM 'cancel'
            UNION ALL SELECT l.package_id FROM step_fruit_proforma_tag_line_rel r
                JOIN step_fruit_package_line l ON l.id=r.tag_line_id
        )
        SELECT EXISTS(SELECT FROM selected s JOIN linked l ON s.id=l.stock_quant_package_id)
          OR EXISTS(SELECT FROM step_fruit_proforma_receipt_rel rel JOIN purchase_order po
                    ON po.id=rel.order_id WHERE rel.picking_id=%s AND po.step_fruit_state IS DISTINCT FROM 'cancel')
          OR EXISTS(SELECT FROM stock_quant_package q JOIN selected s ON q.id=s.id
                    WHERE q.step_interplant_origin_tag_id IS NOT NULL OR q.step_packing_production_id IS NOT NULL
                       OR q.step_fruit_proforma_id IS NOT NULL)
          OR EXISTS(SELECT FROM step_dispatch_guide WHERE picking_id=%s OR step_destination_picking_id=%s)
          OR EXISTS(SELECT FROM stock_picking WHERE id=%s AND (step_interplant_guide_id IS NOT NULL
                    OR step_dispatch_origin_guide_id IS NOT NULL OR step_fruit_reversal_id IS NOT NULL))
    """, [tags.ids] + [wizard.picking_id.id] * 4)
    if wizard.env.cr.fetchone()[0]:
        raise UserError(_('La recepción o sus tarjas ya tienen usos o documentos posteriores.'))
