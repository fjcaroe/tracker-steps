from odoo import Command
from odoo.exceptions import UserError, ValidationError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestMachineryOrderCosts(TransactionCase):
    def test_native_destinations_transfer_cost_once(self):
        company = self.env.company
        usages = self.env['step.hrs.machinery']
        activity = self.env['step.tarja'].create({'folio': 'T278 prueba actividad'})
        packing = self.env['step.packing.production'].create({})
        parent = usages.create({})
        fuel = self.env['product.template'].create({'name': 'T278 combustible', 'standard_price': 100})
        brand = self.env['fleet.vehicle.model.brand'].create({'name': 'T278 marca'})
        model = self.env['fleet.vehicle.model'].create({'brand_id': brand.id, 'name': 'T278 tractor'})
        vehicle = self.env['fleet.vehicle'].create({
            'model_id': model.id, 'company_id': company.id, 'es_maquina': True, 'step_product_id': fuel.id,
        })
        usage = usages.create({
            'step_activity_order_id': activity.id,
            'hrs_machinery_line': [Command.create({
                'machinery_ids': vehicle.id, 'hrs_maquina': 1, 'lrts_combustible': 3,
            })],
        })
        usage.action_listo()
        usage.action_cost()
        usage.action_cost()
        self.assertEqual(activity.step_received_machinery_cost, 300)
        with self.assertRaises(ValidationError), self.cr.savepoint():
            usage.step_packing_order_id = packing
        usage.write({'step_activity_order_id': False, 'step_packing_order_id': packing.id})
        self.assertEqual((activity.step_received_machinery_cost, packing.step_received_machinery_cost), (0, 300))
        usage.write({'step_packing_order_id': False, 'step_machinery_order_id': parent.id})
        self.assertEqual((packing.step_received_machinery_cost, parent.step_received_machinery_cost), (0, 300))
        with self.assertRaises(ValidationError), self.cr.savepoint():
            parent.step_machinery_order_id = usage
        usage.action_draft()
        self.assertEqual(parent.step_received_machinery_cost, 0)
        usage.state = 'accounted'
        with self.assertRaises(UserError), self.cr.savepoint():
            usage.step_machinery_order_id = False
