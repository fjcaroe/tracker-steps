from odoo import Command, _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tools.float_utils import float_compare

from .maquila import NurseryServiceBill as BaseBill


_MATERIAL_SALE = object()


class MaquilaBill(models.Model):
    _inherit = 'step.nursery.service.bill'

    production_id = fields.Many2one(string='Orden de fabricación')
    basis = fields.Selection(string='Base de cobro')
    invoice_id = fields.Many2one(string='Factura de servicio')
    sale_order_id = fields.Many2one(related='production_id.step_nursery_maquila_sale_id', string='Nota de venta de maquila')
    sale_service_line_id = fields.Many2one('sale.order.line', string='Servicio contratado', check_company=True,
                                          ondelete='restrict')
    shipment_ids = fields.Many2many('stock.picking', string='Despachos', check_company=True, copy=False)
    available_shipment_ids = fields.Many2many('stock.picking', compute='_compute_shipments')
    tray_balance = fields.Float('Saldo de bandejas', compute='_compute_tray_balance')
    own_material_ids = fields.Many2many('stock.move', compute='_compute_own_materials', string='Insumos propios')
    material_billing = fields.Selection([('included', 'Incluidos en el precio del servicio'),
        ('separate', 'Se cobran por separado')], string='Tratamiento de insumos')
    material_sale_id = fields.Many2one('sale.order', string='Nota de venta de insumos', readonly=True,
                                      copy=False, check_company=True, ondelete='restrict')
    finished = fields.Boolean(readonly=True, copy=False)
    billing_state = fields.Selection([('issued', 'Emitido'), ('invoiced', 'Facturado'), ('done', 'Terminado')],
                                     compute='_compute_billing_state', string='Estado del cobro')

    @api.depends('invoice_id.state', 'finished')
    def _compute_billing_state(self):
        for bill in self:
            bill.billing_state = ('done' if bill.finished else 'invoiced') if bill.invoice_id.state == 'posted' else 'issued'

    def _plant_delivery_lines(self):
        self.ensure_one()
        production = self.production_id
        if not production.lot_producing_id or not self.partner_id:
            return self.env['stock.move.line']
        # The outgoing lot and product identify the MO even when Odoo split
        # the original picking into backorders or the sale has several MOs.
        return self.env['stock.move.line'].search([
            ('company_id', '=', self.company_id.id), ('state', '=', 'done'),
            ('picking_id.picking_type_code', '=', 'outgoing'), ('picking_id.state', '=', 'done'),
            ('picking_id.partner_id.commercial_partner_id', '=', self.partner_id.commercial_partner_id.id),
            ('lot_id', '=', production.lot_producing_id.id), ('product_id', '=', production.product_id.id),
        ])

    @api.depends('production_id.lot_producing_id', 'production_id.product_id', 'partner_id')
    def _compute_shipments(self):
        for bill in self:
            bill.available_shipment_ids = bill._plant_delivery_lines().picking_id

    def _tray_domain(self):
        self.ensure_one()
        return [('company_id', '=', self.company_id.id),
                ('partner_id.commercial_partner_id', '=', self.partner_id.commercial_partner_id.id)]

    @api.depends('shipment_ids', 'shipment_id', 'company_id', 'partner_id')
    def _compute_tray_balance(self):
        for bill in self:
            shipments = bill.shipment_ids | bill.shipment_id
            loans = self.env['step.nursery.tray.loan']
            if bill.partner_id and loans.has_access('read'):
                domain = bill._tray_domain()
                if shipments:
                    domain += [('shipment_id', 'in', shipments.ids)]
                loans = loans.search(domain)
            bill.tray_balance = sum(loans.mapped('quantity_pending'))

    @api.depends('production_id.move_raw_ids.state', 'production_id.move_raw_ids.move_line_ids.owner_id')
    def _compute_own_materials(self):
        for bill in self:
            bill.own_material_ids = bill.production_id.move_raw_ids.filtered(lambda move: move.state == 'done'
                and move.quantity > 0 and not move._step_seed_custody() and not move.move_line_ids.owner_id)

    @api.onchange('production_id')
    def _onchange_maquila_production(self):
        if self.material_billing:
            lines = self.sale_order_id.order_line.filtered(lambda line: line.product_id.type == 'service'
                and line.product_id.categ_id.step_nursery_maquila and not line.is_downpayment and not line.display_type)
            self.sale_service_line_id = lines if len(lines) == 1 else False
            self.shipment_ids = False
            self._onchange_contracted_service()

    @api.onchange('sale_service_line_id')
    def _onchange_contracted_service(self):
        if self.sale_service_line_id:
            self.service_id = self.sale_service_line_id.product_id
            self.price = self.sale_service_line_id.price_unit

    @api.onchange('basis')
    def _onchange_billing_basis(self):
        if self.basis == 'stage':
            self.material_billing = False
            self.sale_service_line_id = False
            self.shipment_ids = False

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if {'material_sale_id', 'finished'}.intersection(vals):
                raise UserError(_('Use las acciones del cobro para registrar su avance.'))
            line = self.env['sale.order.line'].browse(vals.get('sale_service_line_id'))
            if line:
                line.check_access('read')
                vals.update(service_id=line.product_id.id, price=line.price_unit)
        return super().create(vals_list)

    def write(self, vals):
        if {'material_sale_id', 'finished'}.intersection(vals) or (
                self.material_sale_id and set(vals).intersection({'production_id', 'material_billing', 'sale_service_line_id'})):
            raise UserError(_('La nota de insumos y el estado se actualizan desde las acciones del cobro.'))
        line = self.env['sale.order.line'].browse(vals.get('sale_service_line_id'))
        if line:
            line.check_access('read')
            vals = dict(vals, service_id=line.product_id.id, price=line.price_unit)
        return super().write(vals)

    @api.constrains('sale_service_line_id', 'material_billing', 'basis', 'shipment_ids', 'production_id',
                    'service_id', 'price', 'extra_price', 'extra_product_id')
    def _check_contracted_billing(self):
        for bill in self.filtered('material_billing'):
            line = bill.sale_service_line_id
            if (not line or line.order_id != bill.sale_order_id or line.order_id.state != 'sale'
                    or line.product_id != bill.service_id or bill.service_id.type != 'service'
                    or not bill.service_id.categ_id.step_nursery_maquila or line.display_type or line.is_downpayment
                    or line.order_id.partner_id.commercial_partner_id != bill.partner_id.commercial_partner_id
                    or bill.extra_price or bill.extra_product_id or bill.basis == 'stage'):
                raise ValidationError(_('Seleccione un servicio de la nota de venta confirmada de la orden de maquila.'))
            if (bill.basis == 'plants' and not bill.shipment_ids
                    or bill.shipment_ids - bill._plant_delivery_lines().picking_id):
                raise ValidationError(_('Seleccione despachos validados del lote fabricado para este cliente.'))

    @api.constrains('production_id', 'service_id', 'basis', 'shipment_id', 'tray_loan_id',
                    'price', 'extra_product_id', 'extra_price')
    def _check_billing(self):
        super(MaquilaBill, self.filtered(lambda bill: not bill.material_billing))._check_billing()

    def _lock_contract_billing(self):
        self.ensure_one()
        self.check_access('write')
        self.production_id.check_access('read')
        # All related preparations lock the same MO before reading billed shipments and materials.
        self.env.cr.execute('UPDATE mrp_production SET write_date=write_date WHERE id=%s', [self.production_id.id])
        self.env.cr.execute('SELECT id FROM step_nursery_service_bill WHERE id=%s FOR UPDATE', [self.id])
        self.invalidate_recordset()
        self._check_contracted_billing()

    def _material_billing_records(self):
        self.ensure_one()
        related = self.search([('production_id', '=', self.production_id.id), ('id', '!=', self.id),
                               '|', ('invoice_id', '!=', False), ('material_sale_id', '!=', False)])
        if any(bill.material_billing and bill.material_billing != self.material_billing for bill in related):
            raise UserError(_('Mantenga el tratamiento de insumos que ya se utilizó para esta fabricación.'))
        return related

    def _invoice_action(self):
        self.invoice_id.check_access('read')
        return {'type': 'ir.actions.act_window', 'name': _('Factura de maquila'), 'res_model': 'account.move',
                'res_id': self.invoice_id.id, 'view_mode': 'form', 'target': 'current'}

    def action_create_invoice(self):
        self.ensure_one()
        if not self.material_billing:
            return super().action_create_invoice()
        self._lock_contract_billing()
        if self.invoice_id:
            return self._invoice_action()
        production = self.production_id
        if production.state != 'done' or not production.lot_producing_id:
            raise UserError(_('Termine la orden y registre el lote de salida antes de facturar.'))
        related = self._material_billing_records().filtered('invoice_id')
        if any(bill.basis != self.basis or (bill.shipment_ids | bill.shipment_id) & self.shipment_ids for bill in related):
            raise UserError(_('Esta fabricación ya tiene un cobro por otra base o por los mismos despachos.'))
        line = self.sale_service_line_id
        line.check_access('write')
        self.env.cr.execute('UPDATE sale_order_line SET write_date=write_date WHERE id=%s', [line.id])
        line.invalidate_recordset()
        unit = self.env.ref('uom.product_uom_unit')
        if self.basis == 'trays':
            quantity = unit._compute_quantity(len(production.step_nursery_packages.filtered('step_nursery_sown_at')),
                                              line.product_uom, round=False)
        else:
            deliveries = self._plant_delivery_lines().filtered(lambda item: item.picking_id in self.shipment_ids)
            quantity = sum(item.product_uom_id._compute_quantity(item.quantity, line.product_uom, round=False)
                           for item in deliveries)
        if quantity <= 0 or float_compare(quantity, line.product_uom_qty - line.qty_invoiced,
                                           precision_rounding=line.product_uom.rounding) > 0:
            raise UserError(_('La cantidad debe ser positiva y no superar el saldo de la nota de venta.'))
        values = line.order_id._prepare_invoice()
        values.update(invoice_line_ids=[Command.create(line._prepare_invoice_line(quantity=quantity))])
        invoice = self.env['account.move'].with_company(self.company_id).create(values)
        super(BaseBill, self).write({'invoice_id': invoice.id})
        return self._invoice_action()

    def action_create_material_sale(self):
        self.ensure_one()
        self._lock_contract_billing()
        if self.material_billing != 'separate' or not self.own_material_ids or self.production_id.state != 'done':
            raise UserError(_('Termine la orden y seleccione el cobro separado de los insumos propios.'))
        existing = (self | self._material_billing_records()).filtered('material_sale_id')[:1]
        if existing:
            order = existing.material_sale_id
        else:
            service_sale = self.sale_order_id
            if any(not move.product_id.sale_ok for move in self.own_material_ids):
                raise UserError(_('Habilite para venta los insumos que se cobrarán por separado.'))
            order = self.env['sale.order'].with_company(self.company_id).with_context(
                _nursery_material_sale=_MATERIAL_SALE).create({
                'partner_id': service_sale.partner_id.id, 'company_id': self.company_id.id,
                'pricelist_id': service_sale.pricelist_id.id, 'warehouse_id': service_sale.warehouse_id.id,
                'origin': '%s / %s' % (service_sale.name, self.production_id.name),
                'step_nursery_material_bill_id': self.id,
                'order_line': [Command.create({'product_id': move.product_id.id, 'product_uom': move.product_uom.id,
                    'product_uom_qty': move.quantity}) for move in self.own_material_ids],
            })
            super(BaseBill, self).write({'material_sale_id': order.id})
        order.check_access('read')
        return {'type': 'ir.actions.act_window', 'name': _('Nota de venta de insumos'), 'res_model': 'sale.order',
                'res_id': order.id, 'view_mode': 'form', 'target': 'current'}

    def action_view_statement(self):
        self.ensure_one()
        self.check_access('read')
        self.env['account.move'].check_access('read')
        bills = self.search([('production_id', '=', self.production_id.id)])
        invoices = bills.invoice_id | bills.material_sale_id.invoice_ids
        if self.sale_order_id.step_nursery_maquila_production_ids == self.production_id:
            invoices |= self.sale_order_id.order_line.filtered('is_downpayment').invoice_lines.move_id
        receivables = invoices.line_ids.filtered(lambda line: line.account_id.account_type == 'asset_receivable')
        matches = receivables.matched_debit_ids.debit_move_id | receivables.matched_credit_ids.credit_move_id
        payments = matches.move_id.filtered(lambda move: move.move_type in ('entry', 'out_refund'))
        view = self.env.ref('step_nursery_operations.view_maquila_statement_list')
        return {'type': 'ir.actions.act_window', 'name': _('Estado de cuenta de maquila'), 'res_model': 'account.move',
                'view_mode': 'list,form', 'views': [(view.id, 'list'), (False, 'form')],
                'domain': [('id', 'in', (invoices | payments).ids),
                ('company_id', '=', self.company_id.id)], 'context': {'create': False}}

    def action_view_trays(self):
        self.ensure_one()
        self.check_access('read')
        self.env['step.nursery.tray.loan'].check_access('read')
        return {'type': 'ir.actions.act_window', 'name': _('Cuenta de bandejas'), 'res_model': 'step.nursery.tray.loan',
                'view_mode': 'list,form', 'domain': self._tray_domain(), 'context': {'create': False}}

    def action_finish_billing(self):
        self._lock_contract_billing()
        invoices = (self | self._material_billing_records()).material_sale_id.invoice_ids
        if not self.material_billing or self.invoice_id.state != 'posted' or (self.material_billing == 'separate' and self.own_material_ids
                and not invoices.filtered(lambda invoice: invoice.state == 'posted')):
            raise UserError(_('Contabilice las facturas del servicio y los insumos separados antes de terminar el cobro.'))
        return super(BaseBill, self).write({'finished': True})


class MaterialSale(models.Model):
    _inherit = 'sale.order'

    step_nursery_material_bill_id = fields.Many2one('step.nursery.service.bill', readonly=True, copy=False,
                                                  check_company=True, ondelete='restrict')

    def action_open_maquila_billing(self):
        self.ensure_one()
        self.check_access('read')
        orders = self.step_nursery_maquila_production_ids
        if self.state != 'sale' or not orders:
            raise UserError(_('Asocie la fabricación a la nota de venta confirmada para preparar el cobro.'))
        action = self.env['ir.actions.act_window']._for_xml_id('step_nursery_operations.action_nursery_service_bill')
        action.update(domain=[('production_id', 'in', orders.ids)], context={
            'default_material_billing': 'included', 'default_basis': 'plants',
            'default_production_id': orders.id if len(orders) == 1 else False,
        })
        return action

    @api.model_create_multi
    def create(self, vals_list):
        if self.env.context.get('_nursery_material_sale') is not _MATERIAL_SALE and (
                self.env.context.get('default_step_nursery_material_bill_id')
                or any(vals.get('step_nursery_material_bill_id') for vals in vals_list)):
            raise AccessError(_('Genere la nota de insumos desde su cobro de maquila.'))
        return super().create(vals_list)

    def write(self, vals):
        if 'step_nursery_material_bill_id' in vals:
            raise AccessError(_('La nota de venta conserva su origen en el cobro.'))
        return super().write(vals)


class MaterialSaleLine(models.Model):
    _inherit = 'sale.order.line'

    def _action_launch_stock_rule(self, previous_product_uom_qty=False):
        ordinary = self.filtered(lambda line: not line.order_id.step_nursery_material_bill_id)
        return super(MaterialSaleLine, ordinary)._action_launch_stock_rule(previous_product_uom_qty)

    @api.depends('order_id.step_nursery_material_bill_id', 'state', 'product_uom_qty')
    def _compute_qty_delivered(self):
        super()._compute_qty_delivered()
        for line in self.filtered(lambda line: line.order_id.step_nursery_material_bill_id):
            line.qty_delivered = line.product_uom_qty if line.state == 'sale' else 0


class MaterialCost(models.Model):
    _inherit = 'stock.move'

    step_nursery_material_cost = fields.Monetary(string='Costo total', currency_field='company_currency_id',
                                               compute='_compute_nursery_material_cost')
    step_nursery_material_unit = fields.Monetary(string='Costo unitario', currency_field='company_currency_id',
                                               compute='_compute_nursery_material_cost')
    company_currency_id = fields.Many2one(related='company_id.currency_id')

    @api.depends('quantity', 'stock_valuation_layer_ids.value')
    def _compute_nursery_material_cost(self):
        for move in self:
            move.step_nursery_material_cost = -sum(move.stock_valuation_layer_ids.mapped('value'))
            move.step_nursery_material_unit = move.step_nursery_material_cost / move.quantity if move.quantity else 0
