"""Commercial documents reuse sales, contacts, packing OTs and native packages."""
import base64
import io

import xlsxwriter
from PIL import Image
from odoo import api, fields, models, _
from odoo.exceptions import UserError, ValidationError


_EXPORT_PACKAGING_CHECK = object()


class ProductPackaging(models.Model):
    _inherit = 'product.packaging'

    def _check_company_domain(self, companies):
        if self.env.context.get('_step_export_packaging_check') is _EXPORT_PACKAGING_CHECK:
            return models.check_company_domain_parent_of(self, companies)
        return super()._check_company_domain(companies)


class Partner(models.Model):
    _inherit = 'res.partner'
    step_packing_csp = fields.Char(string='CSP', help='Código de la planta de packing.')


class Package(models.Model):
    _inherit = 'stock.quant.package'
    # Same native OT relation on both installed packing versions; no copied
    # plant master or historical text lookup is needed on the older release.
    step_packing_partner_id = fields.Many2one(related='step_packing_production_id.packing_partner_id', string='Packing')
    step_export_gross_kg = fields.Float(string='Gross Weight', digits='Stock Weight')
    step_export_thermos = fields.Char(string='Thermos')
    step_packing_date = fields.Date(related='step_packing_production_id.date', string='Date Packing')

    @api.constrains('step_export_gross_kg')
    def _check_export_gross(self):
        if any(p.step_export_gross_kg < 0 for p in self):
            raise ValidationError(_('El peso bruto no puede ser negativo.'))


class SaleMode(models.Model):
    _inherit = 'step.export.sale.mode'

    _check_company_domain = models.check_company_domain_parent_of


class Order(models.Model):
    _inherit = 'sale.order'
    step_price_kg = fields.Boolean(string='Precio kg', default=False, tracking=True)
    step_box_pricing = fields.Boolean(string='Cálculo por cajas', copy=True,
        default=lambda self: bool(self.env.context.get('default_step_export_sale') or self.env.context.get('default_step_export_shipment_id') or self.env.context.get('default_step_export_sales_program_id')),
        help='Las notas anteriores conservan sus cantidades hasta aplicar explícitamente el cálculo por cajas.')

    step_export_issue_date = fields.Date(
        string='Fecha de emisión', compute='_compute_export_issue_date', inverse='_inverse_export_issue_date')
    step_export_issue_date_value = fields.Date(copy=False)

    @api.depends('step_export_issue_date_value', 'date_order')
    @api.depends_context('tz')
    def _compute_export_issue_date(self):
        for order in self:
            order.step_export_issue_date = (
                order.step_export_issue_date_value or fields.Date.context_today(order, order.date_order)
            )

    def _inverse_export_issue_date(self):
        for order in self:
            order.step_export_issue_date_value = order.step_export_issue_date

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if any(vals.get(k) for k in ('step_export_sale', 'step_export_shipment_id', 'step_export_sales_program_id')):
                vals.setdefault('step_box_pricing', True)
        orders = super().create(vals_list)
        for order in orders.filtered('step_export_sale_context'):
            values = {}
            if not order.step_export_issue_date_value:
                values['step_export_issue_date_value'] = order.step_export_issue_date
            if 'treasury_due_date' in order._fields and not order.treasury_due_date and order.validity_date:
                values['treasury_due_date'] = order.validity_date
            if values:
                order.write(values)
        return orders

    def write(self, vals):
        if {'step_price_kg', 'step_box_pricing'} & vals.keys() and any(o.state not in ('draft', 'sent') for o in self):
            raise UserError(_('Cambie el criterio de precio únicamente en una nota sin confirmar.'))
        return super().write(vals)

    @api.constrains('step_price_kg', 'step_box_pricing')
    def _check_price_configuration(self):
        self.order_line._check_document_packaging()
        if any(o.step_box_pricing and o.step_price_kg for o in self):
            self.filtered(lambda o: o.step_box_pricing and o.step_price_kg)._check_commercial_ready()

    def _check_commercial_ready(self):
        for line in self.filtered('step_box_pricing').order_line.filtered(lambda l: not l.display_type and l.step_export_charge == 'product'):
            if not line.product_packaging_id or line.step_document_kg_per_box <= 0:
                raise ValidationError(_('Seleccione un embalaje del producto con kilos por caja positivos.'))

    def action_confirm(self):
        self._check_commercial_ready()
        return super().action_confirm()

    def action_apply_box_pricing(self):
        for order in self:
            if order.state not in ('draft', 'sent'):
                raise UserError(_('Aplique el cálculo en una nota sin confirmar.'))
            for line in order.order_line.filtered(lambda l: not l.display_type and l.step_export_charge == 'product'):
                line.write({'product_uom_qty': line.step_export_boxes or line.product_uom_qty, 'price_unit': line.price_unit})
                line.step_document_kg_per_box = line.product_packaging_id.step_export_kg_per_box
            order.step_box_pricing = True
        return True

    def action_print_export_proforma(self):
        self.ensure_one()
        self._check_commercial_ready()
        return self.env.ref('step_sale_export_report.action_proforma').report_action(self, config=False)

    def action_print_export_invoice(self):
        self.ensure_one()
        self._check_commercial_ready()
        return self.env.ref('step_export_document_revision.action_commercial_invoice').report_action(self, config=False)

    def _step_export_report_values(self):
        self._check_commercial_ready()
        return super()._step_export_report_values()


class OrderLine(models.Model):
    _inherit = 'sale.order.line'
    step_export_caliber_id = fields.Many2one(
        'step.management.fruit.caliber', string='Calibre', check_company=True, ondelete='restrict')
    step_document_kg = fields.Float(compute='_compute_document_kg', string='Kilos', digits=(16, 3))
    step_document_uom_id = fields.Many2one(related='product_id.uom_id', string='UdM')
    step_document_kg_per_box = fields.Float(string='Kg por caja acordados', digits=(16, 3),
        compute='_compute_document_packaging', store=True, precompute=True,
        help='Peso del embalaje al seleccionarlo; conserva el precio acordado ante cambios posteriores del maestro.')

    def _check_company(self, fnames=None):
        if fnames is not None and not {'company_id', 'company_ids', 'product_packaging_id'}.intersection(fnames):
            return super()._check_company(fnames)
        export = self.filtered(lambda line: line.product_packaging_id and line.order_id.step_export_sale_context)
        if export:
            scoped = export.with_context(_step_export_packaging_check=_EXPORT_PACKAGING_CHECK)
            super(OrderLine, scoped)._check_company(fnames)
        return super(OrderLine, self - export)._check_company(fnames)

    @api.depends('product_id', 'product_uom_qty', 'product_uom')
    def _compute_product_packaging_id(self):
        box_lines = self.filtered(lambda line: line.order_id.step_box_pricing)
        super(OrderLine, self - box_lines)._compute_product_packaging_id()
        packaging = self.env['product.packaging']
        for line in box_lines:
            if line.product_packaging_id and line.product_packaging_id.product_id == line.product_id:
                continue
            # These quantities already count boxes. The native suggestion
            # treats qty on the master as a divisor of the order quantity.
            choices = packaging.search([
                ('product_id', '=', line.product_id.id),
                ('step_packaging_group', '=', 'export'),
                '|', ('company_id', '=', False), ('company_id', 'parent_of', line.company_id.id),
                ('step_export_kg_per_box', '>', 0),
            ], limit=2) if line.product_id else packaging
            line.product_packaging_id = choices if len(choices) == 1 else False

    @api.onchange('product_packaging_id')
    def _onchange_product_packaging_id(self):
        if not self.order_id.step_box_pricing:
            return super()._onchange_product_packaging_id()

    @api.depends('product_packaging_id')
    def _compute_document_packaging(self):
        for line in self:
            line.step_document_kg_per_box = line.product_packaging_id.step_export_kg_per_box

    @api.depends('product_uom_qty', 'step_document_kg_per_box')
    def _compute_document_kg(self):
        for line in self:
            line.step_document_kg = line.product_uom_qty * line.step_document_kg_per_box

    def _prepare_base_line_for_taxes_computation(self, **kwargs):
        if self.order_id.step_box_pricing and self.order_id.step_price_kg and self.step_export_charge == 'product' and not self.display_type:
            kwargs.setdefault('quantity', self.step_document_kg)
        return super()._prepare_base_line_for_taxes_computation(**kwargs)

    @api.depends('product_uom_qty', 'discount', 'price_unit', 'tax_id', 'order_id.step_price_kg',
                 'order_id.step_box_pricing', 'step_document_kg_per_box', 'step_export_charge')
    def _compute_amount(self):
        return super()._compute_amount()

    def _prepare_invoice_line(self, **optional_values):
        vals = super()._prepare_invoice_line(**optional_values)
        if self.order_id.step_box_pricing and self.order_id.step_price_kg and self.step_export_charge == 'product' and not self.display_type:
            # Stock and invoice quantities remain product units/boxes. Convert
            # the price per kg to price per box for the standard invoice cycle.
            vals['price_unit'] = self.price_unit * self.step_document_kg_per_box
        return vals

    @api.depends('state', 'product_id', 'untaxed_amount_invoiced', 'qty_delivered', 'product_uom_qty',
                 'price_unit', 'discount', 'tax_id', 'order_id.step_price_kg', 'order_id.step_box_pricing',
                 'step_document_kg_per_box', 'step_export_charge')
    def _compute_untaxed_amount_to_invoice(self):
        super()._compute_untaxed_amount_to_invoice()
        for line in self.filtered(lambda l: l.state == 'sale' and l.order_id.step_box_pricing
                and l.order_id.step_price_kg and l.step_export_charge == 'product' and not l.display_type):
            qty = line.qty_delivered if line.product_id.invoice_policy == 'delivery' else line.product_uom_qty
            price = line.price_unit * line.step_document_kg_per_box * (1 - line.discount / 100)
            subtotal = line.tax_id.compute_all(price, currency=line.currency_id, quantity=qty,
                product=line.product_id, partner=line.order_id.partner_shipping_id)['total_excluded']
            line.untaxed_amount_to_invoice = subtotal - line.untaxed_amount_invoiced

    @api.constrains('product_packaging_id', 'product_id', 'product_uom_qty', 'order_id', 'step_export_charge', 'step_document_kg_per_box')
    def _check_document_packaging(self):
        for line in self:
            if line.order_id.step_box_pricing and not line.display_type and line.step_export_charge == 'product':
                package = line.product_packaging_id
                if package and (package.product_id != line.product_id or line.step_document_kg_per_box <= 0):
                    raise ValidationError(_('Seleccione un embalaje del producto con kilos por caja positivos.'))
                if line.order_id.step_price_kg and not package:
                    raise ValidationError(_('Seleccione el embalaje para calcular el precio por kilo.'))


class StockMove(models.Model):
    _inherit = 'stock.move'

    def _check_company(self, fnames=None):
        if fnames is not None and not {'company_id', 'company_ids', 'product_packaging_id'}.intersection(fnames):
            return super()._check_company(fnames)

        def from_export_sale(move):
            if not move.product_packaging_id:
                return False
            line = move.sudo().sale_line_id
            return line.company_id == move.company_id and line.order_id.step_export_sale_context

        export = self.filtered(from_export_sale)
        if export:
            scoped = export.with_context(_step_export_packaging_check=_EXPORT_PACKAGING_CHECK)
            super(StockMove, scoped)._check_company(fnames)
        return super(StockMove, self - export)._check_company(fnames)


class PackingList(models.Model):
    _inherit = 'step.export.packing.list'

    @api.depends('tag_ids.box_count', 'tag_ids.kilos_total', 'tag_ids.step_actual_kg', 'tag_ids.step_tag_line_ids')
    def _compute_totals(self):
        for record in self:
            record.box_qty = sum(record.tag_ids.mapped('box_count'))
            record.kg_qty = sum(tag.step_actual_kg if tag.step_tag_line_ids else tag.kilos_total for tag in record.tag_ids)

    def action_print(self):
        self.ensure_one()
        return self.env.ref('step_export.action_report_export_packing_list').report_action(self, config=False)

    def _document_header(self):
        self.ensure_one()
        self = self.with_context(lang='en_US')
        s = self.shipment_id
        return [('PRODUCT', s.species_id.display_name or ''), ('CNTR', self.container_number or ''),
                ('INVOICE', s.commercial_folio or ', '.join(sorted(set(s.sale_order_ids.mapped('export_document_number'))))),
                ('VESSEL', s.vessel_id.display_name or ''),
                ('ETD', str(s.departure_date or '')), ('ETA', str(s.arrival_date or '')), ('BK', s.booking or ''),
                ('EXPORTER', s.company_id.name), ('IMPORTER', (s.receiver_id or s.consignee_id).name or ''),
                # T85 explicitly requests these printed labels. Keep the ERP's
                # origin/destination relations intact; adapt this document only.
                ('POD', (s.origin_port_id.display_name or s.origin_port or '')),
                ('POL', (s.destination_port_id.display_name or s.destination_port or '')),
                ('TOTAL BOXES', s.box_qty), ('NET WEIGHT', s.kg_qty)]

    def _document_rows(self):
        self.ensure_one()
        self = self.with_context(lang='en_US')
        rows = []
        for tag in self.tag_ids.sorted('name'):
            producers = tag.step_tag_line_ids.producer_id or tag.step_producer_id or tag.owner_id
            rows.append([tag.step_packing_partner_id.step_packing_csp or '', tag.name,
                tag.variedad_id.display_name or '', str(tag.step_packing_date or ''), ', '.join(sorted(set(producers.mapped('cod_csg')) - {False, ''})),
                tag.box_count, tag.step_actual_kg if tag.step_tag_line_ids else tag.kilos_total,
                tag.step_export_gross_kg, tag.step_export_thermos or '', tag.fruit_caliber_id.display_name or ''])
        return rows

    def _document_xlsx(self):
        self.ensure_one()
        stream = io.BytesIO()
        book = xlsxwriter.Workbook(stream, {'in_memory': True, 'strings_to_formulas': False, 'strings_to_urls': False})
        sheet = book.add_worksheet('Packing List')
        title = book.add_format({'bold': True, 'font_size': 20, 'align': 'center'})
        heading = book.add_format({'bold': True, 'border': 1, 'bg_color': '#E9EEF2'})
        cell = book.add_format({'border': 1})
        number = book.add_format({'border': 1, 'num_format': '#,##0.000'})
        sheet.set_landscape(); sheet.fit_to_pages(1, 0); sheet.set_paper(1)
        sheet.set_column('A:J', 17); sheet.set_column('B:B', 23)
        sheet.merge_range('A1:J3', 'PACKING LIST', title)
        if self.company_id.logo:
            logo = base64.b64decode(self.company_id.logo)
            with Image.open(io.BytesIO(logo)) as picture:
                scale = min(100 / picture.width, 55 / picture.height)
            sheet.insert_image('A1', 'logo.png', {'image_data': io.BytesIO(logo),
                                                'x_scale': scale, 'y_scale': scale, 'object_position': 1})
        sheet.write('A5', 'Shipment', heading); sheet.write('B5', self.shipment_number or '', cell)
        sheet.write('F5', 'Dispatch guide', heading); sheet.write('G5', self.guide_id.external_folio or self.guide_id.name, cell)
        for index, (label, value) in enumerate(self._document_header()):
            row, col = (6 + index, 0) if index < 7 else (6 + index - 7, 5)
            sheet.write(row, col, label, heading); sheet.merge_range(row, col + 1, row, col + 3, value, cell)
        columns = ['CSP', 'FOLIO PALLET', 'VARIETY', 'DATE PACKING', 'CSG', 'BOXES', 'NET WEIGHT', 'GROSS WEIGHT', 'THERMOS', 'CALIBRE']
        sheet.write_row(15, 0, columns, heading)
        rows = self._document_rows()
        for ri, values in enumerate(rows, 16):
            for ci, value in enumerate(values):
                sheet.write(ri, ci, value, number if ci in (6, 7) else cell)
        end = 16 + len(rows)
        sheet.write(end, 4, 'TOTAL', heading)
        for col in (5, 6, 7): sheet.write_number(end, col, sum(r[col] for r in rows), number)
        sheet.autofilter(15, 0, max(15, end - 1), 9); sheet.freeze_panes(16, 2)
        sheet.print_area(0, 0, end, 9); sheet.repeat_rows(15)
        book.close()
        return stream.getvalue()

    def action_export_excel(self):
        self.ensure_one()
        self.check_access('read')
        attachment = self.env['ir.attachment'].create({'name': self.name.replace('/', '-') + '.xlsx',
            'datas': base64.b64encode(self._document_xlsx()), 'res_model': self._name, 'res_id': self.id,
            'mimetype': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'})
        return {'type': 'ir.actions.act_url', 'url': '/web/content/%s?download=true' % attachment.id, 'target': 'self'}
