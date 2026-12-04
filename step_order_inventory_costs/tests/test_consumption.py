from odoo import Command
from odoo.exceptions import UserError, ValidationError
from odoo.tests import TransactionCase, tagged

from ..setup import configure_consumption_types


@tagged('post_install', '-at_install')
class TestOrderConsumption(TransactionCase):
    def test_real_consumption_and_return_change_the_harvest_total(self):
        configure_consumption_types(self.env)
        self.env['ir.config_parameter'].sudo().set_param('stock_analytic.limit_validation_to_opt_in', '1')
        company = self.env.company
        picking = self.env['stock.picking']
        picking_type = self.env['stock.picking.type'].search([
            ('sequence_code', '=', 'CON-COS'), ('company_id', '=', company.id),
        ], limit=1)
        if not picking_type:
            warehouse = self.env['stock.warehouse'].search([('company_id', '=', company.id)], limit=1)
            production = self.env['stock.location'].create({
                'name': 'T279 producción', 'company_id': company.id, 'usage': 'production',
            })
            picking_type = self.env['stock.picking.type'].create({
                'name': 'T279 cosecha', 'code': 'internal', 'sequence_code': 'CON-COS',
                'company_id': company.id, 'warehouse_id': warehouse.id,
                'default_location_src_id': warehouse.lot_stock_id.id, 'default_location_dest_id': production.id,
            })
        source = picking_type.default_location_src_id
        destination = picking_type.default_location_dest_id
        accounts = self.env['account.account']
        valuation, expense = accounts.create([
            {'name': 'T279 existencias', 'code': 'T279V', 'account_type': 'asset_current',
             'company_ids': [Command.set(company.ids)]},
            {'name': 'T279 consumo', 'code': 'T279C', 'account_type': 'expense',
             'company_ids': [Command.set(company.ids)]},
        ])
        journal = self.env['account.journal'].create({
            'name': 'T279 Inventario', 'code': 'T279', 'type': 'general', 'company_id': company.id,
        })
        category = self.env['product.category'].create({
            'name': 'T279 insumos', 'property_valuation': 'real_time',
            'property_stock_valuation_account_id': valuation.id,
            'property_stock_account_input_categ_id': expense.id,
            'property_stock_account_output_categ_id': expense.id,
            'property_stock_journal': journal.id,
        })
        product = self.env['product.product'].create({
            'name': 'T279 insumo', 'is_storable': True, 'standard_price': 10, 'categ_id': category.id,
        })
        self.env['stock.quant']._update_available_quantity(product, source, 5)
        farm = self.env['step.fundo'].create({'name': 'T279 fundo', 'company_id': company.id})
        species = self.env['step.especie'].create({
            'name': 'T279 fruta', 'type_especie': 'frutal', 'group_especie': 'baya', 'company_id': company.id,
        })
        tariff = self.env['product.pricelist'].create({
            'name': 'T279 tarifa', 'company_id': company.id, 'currency_id': company.currency_id.id,
            'cosecha': True, 'group_type': 'propio', 'especie_id': species.id,
        })
        order = self.env['step.cosecha.registry'].create({
            'name': 'T279 cosecha', 'type_tarea': 'propio', 'company_id': company.id,
            'product_uom_id': self.env.ref('uom.product_uom_kgm').id,
            'fundo_id': farm.id, 'pricelist_id': tariff.id, 'date': '2026-11-25 12:00:00',
        })
        plan = self.env['account.analytic.plan'].create({'name': 'T279 plan'})
        account = self.env['account.analytic.account'].create({
            'name': 'T279 centro', 'company_id': company.id, 'plan_id': plan.id,
        })
        required = self.env['account.analytic.plan'].sudo().with_company(company).get_relevant_plans(
            product=product.id, picking_type=picking_type.id, business_domain='stock_move', company_id=company.id,
        )
        for dimension in required:
            if dimension['applicability'] == 'mandatory' and dimension['id'] != plan.id:
                account |= self.env['account.analytic.account'].create({
                    'name': 'T279 dimensión obligatoria', 'company_id': company.id, 'plan_id': dimension['id'],
                })
        distribution = {','.join(map(str, sorted(account.ids))): 100.0}

        issue = picking.create({
            'picking_type_id': picking_type.id, 'company_id': company.id,
            'location_id': source.id, 'location_dest_id': destination.id,
            'move_ids': [Command.create({
                'name': product.name, 'product_id': product.id, 'product_uom': product.uom_id.id,
                'product_uom_qty': 3, 'location_id': source.id, 'location_dest_id': destination.id,
                'analytic_distribution': distribution,
            })],
        })
        issue.action_confirm()
        issue.action_assign()
        issue.move_ids.picked = True
        with self.assertRaises(UserError), self.cr.savepoint():
            issue.button_validate()
        activity = self.env['step.tarja'].create({'name': 'T279 actividad'})
        with self.assertRaises(ValidationError), self.cr.savepoint():
            issue.step_consumption_activity_id = activity
        issue.step_consumption_harvest_id = order
        self.assertEqual(order.step_inventory_consumption_cost, 0)
        issue.button_validate()
        self.assertEqual(issue.state, 'done')
        self.assertEqual(issue.move_ids.move_line_ids.analytic_distribution, distribution)
        accounts = issue.move_ids.stock_valuation_layer_ids.account_move_id.line_ids
        self.assertTrue(accounts)
        self.assertEqual(accounts.filtered(lambda row: row.account_id != valuation).analytic_distribution, distribution)
        self.assertEqual(order.step_inventory_consumption_cost, 30)
        self.assertEqual(order.harvest_cost_base, 30)
        with self.assertRaises(UserError), self.cr.savepoint():
            issue.step_consumption_harvest_id = False

        wizard = self.env['stock.return.picking'].with_context(
            active_model='stock.picking', active_id=issue.id, active_ids=issue.ids,
        ).create({'picking_id': issue.id})
        wizard.product_return_moves.quantity = 1
        reversal = picking.browse(wizard.action_create_returns()['res_id'])
        reversal.move_ids.quantity = 1
        reversal.move_ids.picked = True
        reversal.button_validate()
        self.assertEqual(reversal.state, 'done')
        self.assertEqual(reversal.step_consumption_harvest_id, order)
        self.assertEqual(order.step_inventory_consumption_cost, 20)
        self.assertEqual(order.harvest_cost_base, 20)

        outgoing = picking_type.warehouse_id.out_type_id or self.env['stock.picking.type'].search([
            ('company_id', '=', company.id), ('code', '=', 'outgoing'),
        ], limit=1)
        customer = self.env.ref('stock.stock_location_customers')
        delivery = picking.create({
            'picking_type_id': outgoing.id, 'company_id': company.id,
            'location_id': source.id, 'location_dest_id': customer.id,
            'move_ids': [Command.create({
                'name': product.name, 'product_id': product.id, 'product_uom': product.uom_id.id,
                'product_uom_qty': 1, 'location_id': source.id, 'location_dest_id': customer.id,
            })],
        })
        delivery.action_confirm()
        delivery.action_assign()
        delivery.move_ids.picked = True
        delivery.button_validate()
        self.assertEqual(delivery.state, 'done')
        self.assertFalse(delivery.move_ids.analytic_distribution)
