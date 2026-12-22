from datetime import timedelta

from odoo import Command, fields
from odoo.exceptions import ValidationError
from odoo.tests import TransactionCase, tagged

from ..application_average import _application_costs


@tagged("post_install", "-at_install")
class TestApplicationAverage(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        env.user.write({"groups_id": [Command.link(env.ref("step_nursery_operations.group_nursery_operator").id)]})
        cls.wizard = env["step.nursery.application.average"]
        cls.season = env["step.temporada"].create({"name": "QA Temporada aplicaciones"})
        cls.warehouse = env["stock.warehouse"].search([("company_id", "=", env.company.id)], limit=1)
        cls.customer = env["res.partner"].create({"name": "QA Cliente aplicaciones"})
        cls.plant, cls.material, tray = env["product.product"].create([
            {"name": "QA Planta para aplicaciones", "is_storable": True, "tracking": "lot"},
            {"name": "QA Fertilizante", "is_storable": True, "standard_price": 2},
            {"name": "QA Bandeja para aplicaciones", "is_storable": True},
        ])
        species = env["step.especie"].create({
            "name": "QA Especie aplicaciones", "type_especie": "frutal", "group_especie": "baya",
        })
        cls.cycle = env["step.nursery.cycle"].create({
            "name": "QA Ciclo aplicaciones", "species_id": species.id, "season_id": cls.season.id,
            "cycle_days": 35, "extra_pct": 10, "tray_id": tray.id, "cells_per_tray": 128,
        })
        cls.bom = env["mrp.bom"].create({
            "product_tmpl_id": cls.plant.product_tmpl_id.id, "product_qty": 1,
            "bom_line_ids": [Command.create({"product_id": cls.material.id, "product_qty": 1})],
        })
        cls.irrigation = env["step.agriculture.irrigation"].create({
            "name": "QA Aplicación de vivero", "step_nursery_fertigation": True,
            "step_nursery_applied_at": fields.Datetime.now(), "slo_riego": False,
        })

    def _order(self, qty, *, treated=True, close=True):
        sale = self.env["sale.order"].create({
            "partner_id": self.customer.id, "warehouse_id": self.warehouse.id,
            "commitment_date": fields.Datetime.now() + timedelta(days=45),
            "order_line": [Command.create({"product_id": self.plant.id, "product_uom_qty": qty, "price_unit": 10})],
        })
        plan = self.env["step.nursery.plan"].create({
            "sale_line_id": sale.order_line.id, "promised_at": sale.commitment_date,
            "cycle_id": self.cycle.id, "bom_id": self.bom.id,
        })
        sale.action_confirm()
        plan.action_create_production()
        order = plan.production_id
        if not close:
            return order
        self.env["stock.quant"]._update_available_quantity(self.material, order.location_src_id, order.product_qty)
        order.action_confirm()
        order.action_assign()
        if treated:
            order.move_raw_ids.step_nursery_irrigation_id = self.irrigation
        order.lot_producing_id = self.env["stock.lot"].create({
            "name": f"QA-APLIC-{order.id}", "product_id": self.plant.id, "company_id": self.env.company.id,
        })
        order.qty_producing = order.product_qty
        order.move_raw_ids.picked = True
        order.button_mark_done()
        self.assertEqual(order.state, "done")
        return order

    def test_weighted_reference_includes_untreated_orders_and_excludes_open(self):
        treated = self._order(100)
        other = self._order(200, treated=False)
        self._order(300, close=False)
        before = treated.move_raw_ids.stock_valuation_layer_ids.mapped("value")
        report = self.wizard.create({"season_id": self.season.id, "budget_plants": 3000})
        self.assertTrue(report.ready)
        self.assertEqual((report.order_count, report.open_count, report.untreated_count), (2, 1, 1))
        self.assertEqual(report.total_cost, 256)
        self.assertEqual(report.good_plants, 128 + 256)
        self.assertAlmostEqual(report.cost_per_plant, 2 / 3, places=6)
        self.assertEqual(report.estimate, 2000)
        domain = report.action_open_consumption()["domain"]
        self.assertEqual(self.env["stock.move"].search(domain), treated.move_raw_ids)
        orders = self.env["mrp.production"].search(report.action_open_orders()["domain"])
        self.assertEqual(set(orders.ids), {treated.id, other.id})
        self.assertEqual(treated.move_raw_ids.stock_valuation_layer_ids.mapped("value"), before)

    def test_trays_and_unknown_production_are_not_a_zero_rate(self):
        self.cycle.quantity_basis = "trays"
        self._order(100)
        report = self.wizard.create({"season_id": self.season.id})
        self.assertFalse(report.ready)
        self.assertEqual((report.order_count, report.covered_count), (1, 0))
        empty = self.env["step.temporada"].create({"name": "QA Sin fabricación"})
        report.season_id = empty
        self.assertEqual((report.order_count, report.move_count), (0, 0))
        self.assertFalse(report.ready)

    def test_methods_are_exclusive_and_catalog_prices_are_not_actuals(self):
        def move(method, amount, source="valued", **values):
            return self.env["stock.move"].new({
                "step_nursery_manual_method": method, "step_nursery_actual_material_cost": amount,
                "step_nursery_material_cost_source": source, **values,
            })

        moves = [
            move("irrigation", 12), move("pump", 35),
            move("pump", 18, step_nursery_irrigation_id=self.irrigation.id),
            move("irrigation", 5, step_nursery_foliar_id=self.env["step.agriculture.application"].new({})),
            move("irrigation", 500, "catalog"), move("pump", 0),
        ]
        self.assertEqual(_application_costs(moves), (30, 40, 2))

    def test_manual_history_never_adds_to_odoo_and_rounds_only_the_estimate(self):
        self._order(100)
        report = self.wizard.create({
            "source": "history", "season_id": self.season.id, "historical_cost": 1000000,
            "historical_plants": 3000000, "budget_plants": 3000000,
        })
        self.assertTrue(report.ready)
        self.assertEqual((report.move_count, report.order_count), (0, 0))
        self.assertEqual(report.estimate, 1000000)
        with self.assertRaises(ValidationError):
            report.action_open_consumption()
        report.source = "odoo"
        self.assertEqual(report.total_cost, 256)
        self.assertEqual(report.good_plants, 128)
        report.source = "history"
        report.historical_plants = 0
        self.assertFalse(report.ready)
        report.historical_cost = -1
        with self.assertRaises(ValidationError):
            report._compute_reference()
