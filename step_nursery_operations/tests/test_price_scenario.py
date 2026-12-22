from odoo import Command
from odoo.exceptions import AccessError, ValidationError
from odoo.tests import TransactionCase, tagged
from odoo.tests.common import new_test_user

from ..price_scenario import _target_price
from . import test_cost_per_plant


@tagged("post_install", "-at_install")
class TestNurseryPriceScenario(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env.user.write({"groups_id": [Command.link(cls.env.ref(group).id) for group in (
            "step_nursery_operations.group_nursery_operator", "sales_team.group_sale_salesman_all_leads",
            "account.group_account_user",
        )]})

    def _trial(self, basis):
        # Use the same valued lot and 128-cell recipe as the actual unit cost tests.
        production = test_cost_per_plant.TestNurseryPlantCost._close_order(self, basis)
        action = production.action_nursery_price_scenario()
        self.assertEqual(action["target"], "new")
        return self.env[action["res_model"]].new({
            "production_id": production.id, "quantity": action["context"]["default_quantity"],
            "net_price": 4, "target_margin": 25,
        })

    def test_plants_exclude_extra_sowing_from_sales(self):
        trial = self._trial("plants")
        line = trial.production_id.step_nursery_plan_ids.sale_line_id
        original = line.price_unit
        self.assertEqual(trial.quantity, 100)
        self.assertEqual(trial.production_id.product_qty, 128)
        self.assertAlmostEqual(trial.standard_cost, 2.56)
        self.assertAlmostEqual(trial.actual_cost, 2)
        self.assertAlmostEqual(trial.standard_margin, 36)
        self.assertAlmostEqual(trial.actual_margin, 50)
        trial.net_price = 1
        self.assertLess(trial.actual_margin, 0)
        self.assertEqual(line.price_unit, original)
        trial.target_margin = 100
        with self.assertRaises(ValidationError):
            trial._compute_prices()

    def test_material_price_is_a_projection_only(self):
        trial = self._trial("plants")
        material = trial.material_ids.ensure_one()
        original = material.standard_price
        trial.material_id = material
        trial._onchange_material()
        self.assertAlmostEqual(trial.scenario_margin, trial.standard_margin)
        self.assertEqual(trial.material_qty, 128)
        trial.proposed_price = 2.5
        self.assertAlmostEqual(trial.scenario_cost, 3.2)
        self.assertAlmostEqual(trial.scenario_margin, 20)
        self.assertAlmostEqual(trial.standard_margin, 36)
        self.assertAlmostEqual(trial.actual_margin, 50)
        self.assertAlmostEqual(material.standard_price, original)
        self.assertEqual(trial.production_id.move_raw_ids.product_uom_qty, 128)
        trial.material_id = False
        self.assertAlmostEqual(trial.scenario_margin, trial.standard_margin)

    def test_trays_stay_in_trays(self):
        trial = self._trial("trays")
        self.assertEqual(trial.quantity, 100)
        self.assertEqual(trial.standard_cost, 2)
        self.assertEqual(trial.actual_cost, 2)
        trial.quantity = 10
        self.assertEqual(trial.revenue, 40)
        self.assertEqual(trial.standard_margin, 50)
        self.assertEqual(trial.actual_profit, 20)

    def test_rounding_preserves_target_and_break_even(self):
        self.assertEqual(_target_price(100, 3, 25, 1, 2), 133.34)
        self.assertEqual(_target_price(8, 1, 20, 1, 2), 10)
        self.assertEqual(_target_price(2.56, 100, 0, 1, 2), 2.56)
        self.assertEqual(_target_price(0.21, 1, 50, 1, 2), 1)

    def test_production_only_profile_cannot_read_sale_price(self):
        # User creation invalidates the cache of the in-memory price wizard.
        production = self._trial("plants").production_id._origin
        self.assertTrue(production)
        operator = new_test_user(
            self.env, login="qa-nursery-scenario-operator",
            groups="step_nursery_operations.group_nursery_operator",
            company_id=self.env.company.id, company_ids=[Command.set(self.env.company.ids)],
        )
        with self.assertRaises(AccessError):
            production.with_user(operator).action_nursery_price_scenario()
