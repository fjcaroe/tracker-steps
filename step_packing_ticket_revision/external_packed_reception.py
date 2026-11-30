from odoo import _, models
from odoo.exceptions import ValidationError
from odoo.tools.float_utils import float_compare

from .external_reception import normalized


class PackedReception(models.Model):
    _inherit = 'stock.picking'

    def _external_packed_receipts(self):
        return self.filtered(lambda picking: picking.step_fruit_reception_kind == 'packed'
                             and picking.step_external_reception_folio
                             and picking.state not in ('done', 'cancel'))

    def button_validate(self):
        with self.env.cr.savepoint():
            for picking in self._external_packed_receipts():
                if not picking.move_ids:
                    picking.action_prepare_fruit_stock()
                picking._check_external_export_stock()
            return super().button_validate()

    def action_prepare_fruit_stock(self):
        self.ensure_one()
        if self._external_packed_receipts():
            with self.env.cr.savepoint():
                self._prepare_external_export_tags()
                result = super().action_prepare_fruit_stock()
                by_package = {line.result_package_id.id: line.move_id for line in self.move_line_ids}
                for row in self.fruit_tag_line_ids:
                    by_package[row.package_id.id].product_packaging_id = row.packaging_id
                return result
        return super().action_prepare_fruit_stock()

    def _check_external_export_stock(self):
        self.ensure_one()
        lines = self.move_line_ids.grouped('result_package_id')
        kg = self.env.ref('uom.product_uom_kgm')
        for row in self.fruit_tag_line_ids:
            stock_lines = lines.get(row.package_id, self.env['stock.move.line'])
            uom = row.product_id.uom_id
            stock_qty = (kg._compute_quantity(row.kilos, uom, round=False)
                         if uom.category_id == kg.category_id else row.box_count * row.packaging_id.qty)
            actual_qty = sum(line.product_uom_id._compute_quantity(line.quantity, uom, round=False)
                             for line in stock_lines)
            if (not stock_lines or stock_lines.product_id != row.product_id
                    or row.package_id.step_packaging_id != row.packaging_id
                    or row.package_id.box_count != row.box_count
                    or float_compare(stock_qty, actual_qty, precision_rounding=uom.rounding)):
                raise ValidationError(_('La tarja %s no coincide con las operaciones preparadas.', row.tag_number))

    def _prepare_external_export_tags(self):
        self.ensure_one()
        self.check_access('write')
        self.env.cr.execute('SELECT id FROM stock_picking WHERE id=%s FOR UPDATE', [self.id])
        self.invalidate_recordset()
        rows = self.fruit_tag_line_ids
        producer = self.fruit_fundo_id.partner_id
        if self.state in ('done', 'cancel') or not rows or self.move_ids or rows.package_id:
            raise ValidationError(_('Prepare una recepción embalada abierta y sin movimientos ni tarjas creadas.'))
        if not producer or not normalized(self.step_fruit_origin_class_id.name).startswith('exportacion'):
            raise ValidationError(_('Seleccione el fundo y la clase de fruta de exportación.'))
        tags = [row.tag_number.strip() if row.tag_number else '' for row in rows]
        if not all(tags) or len(tags) != len(set(tags)):
            raise ValidationError(_('Cada línea requiere un número de tarja distinto.'))
        for tag in sorted(tags):
            self.env.cr.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,0))',
                                ['steps-process-tag:' + tag])
        packages = self.env['stock.quant.package']
        if packages.sudo().search_count([('name', 'in', tags)], limit=1):
            raise ValidationError(_('Alguna tarja de exportación ya existe en Inventario.'))
        kg = self.env.ref('uom.product_uom_kgm')
        for row, tag in zip(rows, tags):
            if (row.packaging_id.step_packaging_group != 'export'
                    or row.packaging_id.product_id != row.product_id
                    or row.box_count <= 0 or row.kilos <= 0
                    or float_compare(row.box_count, round(row.box_count), precision_digits=6)):
                raise ValidationError(_('Tarja %s: revise el producto, el embalaje de exportación, cajas y kilos.', tag))
            uom = row.product_id.uom_id
            quantity = (kg._compute_quantity(row.kilos, uom, round=False)
                        if uom.category_id == kg.category_id else row.box_count * row.packaging_id.qty)
            row.write({'quantity': quantity, 'uom_id': uom.id})
            row.package_id = packages.create({
                'name': tag, 'is_fruit_tag': True, 'step_tag_kind': 'E',
                'step_packing_result': 'export', 'step_producer_id': producer.id,
                'fundo_id': self.fruit_fundo_id.id, 'especie_id': self.fruit_species_id.id,
                'variedad_id': row.variety_id.id, 'step_export_season_id': self.fruit_season_id.id,
                'fruit_type': self.step_fruit_type, 'fruit_category_id': self.fruit_category_id.id,
                'fruit_class_id': self.step_fruit_origin_class_id.id,
                'harvest_date': self.fruit_harvest_date, 'step_packaging_id': row.packaging_id.id,
                'box_count': row.box_count,
            })
