from odoo import _, fields, models
from odoo.exceptions import AccessError, ValidationError


class Company(models.Model):
    _inherit = 'res.company'

    export_auto_analytic = fields.Boolean(
        string='Distribución analítica automática de exportación', default=True,
        help='Al confirmar una nota de venta con folio único, imputa temporada, especie y embarque. '
             'La factura de exportación vinculada usa las mismas dimensiones.',
    )


class SaleOrder(models.Model):
    _inherit = 'sale.order'

    export_analytic_season_id = fields.Many2one(
        'step.temporada', string='Temporada de la distribución', readonly=True, copy=False,
    )

    def write(self, values):
        if 'export_analytic_season_id' in values:
            raise AccessError(_('La temporada analítica se asigna al confirmar la nota.'))
        return super().write(values)

    def _uses_export_analytics(self):
        self.ensure_one()
        return (self.step_export_sale_context and self.export_folio
                and self.export_folio_mode == 'shared' and self.company_id.export_auto_analytic)

    def _find_export_analytic_season(self):
        self.ensure_one()
        order = self.with_context(tz=self.company_id.resource_calendar_id.tz or 'UTC')
        document_date = fields.Datetime.context_timestamp(order, order.date_order).date()
        accounts = self.env['account.analytic.account'].sudo()
        seasons = self.env['step.temporada'].sudo().search([
            ('start_date', '<=', document_date), ('end_date', '>=', document_date),
            ('cost_id.active', '=', True),
        ])
        allowed_accounts = seasons.cost_id.filtered_domain(accounts._check_company_domain(order.company_id))
        seasons = seasons.filtered(lambda season: season.cost_id in allowed_accounts)
        # The analytic account defines the posting company. The season itself
        # may come from a shared agricultural catalog in a different company.
        own_seasons = seasons.filtered(lambda season: season.cost_id.company_id == order.company_id)
        seasons = own_seasons or seasons
        if len(seasons) != 1:
            raise ValidationError(_(
                'El folio %(folio)s requiere una temporada única para %(date)s con cuenta analítica activa de la empresa.',
                folio=order.export_folio, date=fields.Date.to_string(document_date),
            ))
        return seasons

    def _export_analytic_distribution(self, product, distribution, season):
        self.ensure_one()
        order = self.sudo()
        species = product.sudo().step_export_species_id
        if not species:
            species = (order.step_export_sales_program_id.species_id
                       or order.step_export_shipment_id.species_id
                       or order.order_line.product_id.step_export_species_id)
        if len(species) != 1 or not species.cost_id:
            raise ValidationError(_(
                'El folio %(folio)s requiere una especie con cuenta de centro de costos para %(product)s.',
                folio=order.export_folio, product=product.display_name or _('la línea sin producto'),
            ))
        managed = season.cost_id | species.cost_id | order.export_analytic_account_id
        model = self.env['account.analytic.account'].sudo()
        allowed = managed.filtered('active').filtered_domain(model._check_company_domain(order.company_id))
        plans = managed.root_plan_id
        if len(managed) != 3 or len(plans) != 3 or len(allowed) != 3:
            raise ValidationError(_(
                'Revise las cuentas activas y los planes de Temporada, Centro de costos y Embarque del folio %s.',
                order.export_folio,
            ))

        result = {}
        for key, percent in (distribution or {}).items():
            previous = model.browse([int(account_id) for account_id in key.split(',')]).exists()
            remaining = previous.filtered(lambda account: account.root_plan_id not in plans)
            if remaining:
                other_key = ','.join(str(account_id) for account_id in sorted(remaining.ids))
                result[other_key] = result.get(other_key, 0) + percent
        result[','.join(str(account_id) for account_id in sorted(managed.ids))] = 100.0
        return result

    def action_confirm(self):
        notes = self.filtered(lambda order: order.state in ('draft', 'sent') and order._uses_export_analytics())
        notes._ensure_export_analytic_accounts()
        for order in notes:
            season = order._find_export_analytic_season()
            super(SaleOrder, order).write({'export_analytic_season_id': season.id})
            for line in order.order_line.filtered(lambda row: not row.display_type and row.product_id):
                line.analytic_distribution = order._export_analytic_distribution(
                    line.product_id, line.analytic_distribution, season,
                )
        return super().action_confirm()

    def _get_invoice_grouping_keys(self):
        return [*super()._get_invoice_grouping_keys(), 'export_folio_sale_order_id']


class SaleOrderLine(models.Model):
    _inherit = 'sale.order.line'

    def _prepare_invoice_line(self, **optional_values):
        values = super()._prepare_invoice_line(**optional_values)
        if (values.get('display_type') == 'product' and self.order_id.export_analytic_season_id
                and self.analytic_distribution):
            values['analytic_distribution'] = self.analytic_distribution
        return values


class AccountMove(models.Model):
    _inherit = 'account.move'

    def _post(self, soft=True):
        today = fields.Date.context_today(self)
        invoices = self.filtered(lambda invoice: invoice.state == 'draft' and invoice.move_type == 'out_invoice'
                                 and (not soft or not invoice.date or invoice.date <= today))
        for move in invoices:
            source = move.sudo()
            order = source.export_folio_sale_order_id or source.step_export_shipment_id.folio_sale_order_id
            if not order or not order._uses_export_analytics():
                continue
            if order.company_id != move.company_id or order.state != 'sale':
                raise ValidationError(_('Seleccione una nota de exportación confirmada de la empresa de la factura.'))
            season = order.export_analytic_season_id or order._find_export_analytic_season()
            for line in move.invoice_line_ids.filtered(lambda row: row.display_type == 'product'):
                if line.sudo().sale_line_ids.order_id - order:
                    raise ValidationError(_('Emita una factura de exportación por folio comercial.'))
                line.analytic_distribution = order._export_analytic_distribution(
                    line.product_id, line.analytic_distribution, season,
                )
        return super()._post(soft=soft)
