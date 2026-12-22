from odoo import Command
from odoo.exceptions import ValidationError
from odoo.tests import TransactionCase, tagged

from ..substrate import _blend


@tagged("post_install", "-at_install")
class TestSubstrate(TransactionCase):

    def test_bag_count_and_volume_are_different(self):
        # Sample sizes and yields for unit tests only.
        for multiple in (1, 2, 10):
            share, qty = _blend(4, 100, 50, 20, 5, 70, 2 * multiple, multiple, "bags")
            self.assertEqual(share, 80)
            self.assertAlmostEqual(qty[0], .64)
            self.assertAlmostEqual(qty[1], .08)
        self.assertEqual(_blend(4, 100, 100, 20, 5, 70, 1, 1, "bags")[0], 50)
        self.assertAlmostEqual(_blend(4, 100, 100, 20, 5, 70, 2, 1, "bags")[0], 200 / 3)
        share, qty = _blend(4, 100, 50, 20, 5, 70, 2, 1, "percent")
        self.assertEqual(share, 80)
        self.assertAlmostEqual(qty[0], .56)
        self.assertAlmostEqual(qty[1], .12)
        self.assertIsNone(_blend(4, 0, 50, 20, 5, 70, 2, 1, "bags"))
        self.assertIsNone(_blend(4, 100, 50, 20, 5, 70, 2, 0, "bags"))
        self.assertIsNone(_blend(4, 100, 50, 20, 5, 100, 2, 1, "percent"))

    def test_recipe_by_tray_or_plant_replaces_only_managed_components(self):
        self.env.user.write({"groups_id": [
            Command.link(self.env.ref("step_nursery_operations.group_nursery_manager").id),
        ]})
        kg = self.env.ref("uom.product_uom_kgm")
        company = self.env.company
        peat, perlite = self.env["product.product"].create([
            {"name": name, "is_storable": True, "uom_id": kg.id, "uom_po_id": kg.id, "standard_price": price}
            for name, price in [("QA Turba", 100), ("QA Perlita", 200)]
        ])
        bag1, bag2 = self.env["product.packaging"].create([
            {"name": name, "product_id": product.id, "qty": qty, "step_nursery_bag_liters": liters,
             "company_id": company.id}
            for name, product, qty, liters in [("Saco A", peat, 20, 100), ("Saco B", perlite, 5, 50)]
        ])
        tray, plant, seed = self.env["product.product"].create([
            {"name": "QA Bandeja", "step_nursery_tray_cells": 128, "step_nursery_tray_liters": 4},
            {"name": "QA Plantín"}, {"name": "QA Semilla"},
        ])
        bom = self.env["mrp.bom"].create({
            "product_tmpl_id": plant.product_tmpl_id.id, "product_qty": 128, "company_id": company.id,
            "bom_line_ids": [Command.create({"product_id": seed.id, "product_qty": 128})],
        })
        center = self.env["mrp.workcenter"].create({"name": "QA Preparación", "company_id": company.id})
        stage = self.env["mrp.routing.workcenter"].create({
            "name": "QA Mezcla", "workcenter_id": center.id, "bom_id": bom.id, "step_nursery_days": 1,
        })
        species = self.env["step.especie"].create({
            "name": "QA Sustrato", "type_especie": "frutal", "group_especie": "baya",
        })
        season = self.env["step.temporada"].create({"name": "QA Ciclo mezcla"})
        cycle = self.env["step.nursery.cycle"].create({
            "name": "QA Sustrato", "company_id": company.id, "species_id": species.id,
            "season_id": season.id, "cycle_days": 30, "tray_id": tray.id, "cells_per_tray": 128,
            "extra_pct": 0, "product_id": plant.id, "operation_ids": [Command.link(stage.id)],
            "mix_operation_id": stage.id, "mix_method": "percent", "peat_target": 70,
            "peat_bag_id": bag1.id, "perlite_bag_id": bag2.id, "peat_bags": 2, "perlite_bags": 1,
        })
        self.assertAlmostEqual(cycle.mix_unit_cost, 80)
        cycle.action_apply_substrate()
        cycle.action_apply_substrate()
        self.assertEqual(len(bom.bom_line_ids), 3)
        self.assertEqual(bom.bom_line_ids.filtered("step_nursery_mix_role").operation_id, stage)
        self.assertEqual(bom.bom_line_ids.filtered(lambda line: line.product_id == seed).product_qty, 128)
        self.assertAlmostEqual(bom.bom_line_ids.filtered(lambda line: line.product_id == peat).product_qty, .56)
        self.assertAlmostEqual(bom.bom_line_ids.filtered(lambda line: line.product_id == perlite).product_qty, .12)
        cycle.write({"quantity_basis": "trays", "mix_method": "bags"})
        cycle.action_apply_substrate()
        self.assertAlmostEqual(bom.bom_line_ids.filtered(lambda line: line.product_id == peat).product_qty, .64 * 128)
        self.assertAlmostEqual(bom.bom_line_ids.filtered(lambda line: line.product_id == perlite).product_qty, .08 * 128)
        with self.assertRaises(ValidationError), self.cr.savepoint():
            cycle.perlite_bag_id = bag1
            cycle.action_apply_substrate()
        with self.assertRaises(ValidationError), self.cr.savepoint():
            bom.write({"bom_line_ids": [Command.create({"product_id": peat.id, "product_qty": 1})]})
            cycle.action_apply_substrate()
