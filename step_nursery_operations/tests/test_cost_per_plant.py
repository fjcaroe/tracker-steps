from datetime import timedelta
from unittest.mock import patch

from odoo import Command, fields
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestNurseryPlantCost(TransactionCase):
    def _close_order(self, basis="plants"):
        env = self.env
        company = env.company
        unit = env.ref("uom.product_uom_unit")
        warehouse = env["stock.warehouse"].search([("company_id", "=", company.id)], limit=1)
        plant, seed, tray = env["product.product"].create([
            {"name": "QA Plantín costo", "is_storable": True, "tracking": "lot", "uom_id": unit.id},
            {"name": "QA Semilla costo", "is_storable": True, "uom_id": unit.id, "standard_price": 2},
            {"name": "QA Bandeja costo", "is_storable": True, "uom_id": unit.id},
        ])
        species = env["step.especie"].create({
            "name": "QA Especie costo", "type_especie": "frutal", "group_especie": "baya",
        })
        season = env["step.temporada"].create({"name": "QA Temporada costo"})
        cycle = env["step.nursery.cycle"].create({
            "name": "QA Ciclo costo", "species_id": species.id, "season_id": season.id,
            "cycle_days": 35, "extra_pct": 10, "tray_id": tray.id, "cells_per_tray": 128,
            "quantity_basis": basis,
        })
        bom = env["mrp.bom"].create({
            "product_tmpl_id": plant.product_tmpl_id.id, "product_qty": 1,
            "bom_line_ids": [Command.create({"product_id": seed.id, "product_qty": 1})],
        })
        customer = env["res.partner"].create({"name": "QA Cliente costo por planta"})
        sale = env["sale.order"].create({
            "partner_id": customer.id, "warehouse_id": warehouse.id,
            "commitment_date": fields.Datetime.now() + timedelta(days=42),
            "order_line": [Command.create({"product_id": plant.id, "product_uom_qty": 100, "price_unit": 100})],
        })
        plan = env["step.nursery.plan"].create({
            "sale_line_id": sale.order_line.id, "promised_at": sale.commitment_date,
            "cycle_id": cycle.id, "bom_id": bom.id,
        })
        sale.action_confirm()
        plan.action_create_production()
        mo = plan.production_id
        lot = env["stock.lot"].create({"name": "QA-COSTO-PLANTA", "product_id": plant.id, "company_id": company.id})
        env["stock.quant"]._update_available_quantity(seed, mo.location_src_id, mo.product_qty)
        mo.action_confirm()
        mo.action_assign()
        self.assertFalse(mo.step_nursery_useful_plants)
        mo.lot_producing_id = lot
        mo.qty_producing = mo.product_qty
        mo.move_raw_ids.picked = True
        self.assertEqual(mo.move_raw_ids.step_nursery_material_cost_source, "catalog")
        mo.button_mark_done()
        self.assertEqual(mo.state, "done")
        self.assertEqual(mo.move_raw_ids.step_nursery_material_cost_source, "valued")
        return mo

    def test_useful_plants_change_after_scrap_without_revaluing_stock(self):
        mo = self._close_order()
        self.assertEqual(mo.step_nursery_useful_plants, 128)
        self.assertEqual(mo.step_nursery_total_per_plant, 2)
        for kind, qty in [("normal", 8), ("abnormal", 4)]:
            scrap = self.env["stock.scrap"].create({
                "product_id": mo.product_id.id, "product_uom_id": mo.product_uom_id.id,
                "lot_id": mo.lot_producing_id.id, "scrap_qty": qty, "location_id": mo.location_dest_id.id,
                "company_id": mo.company_id.id, "step_nursery_waste_kind": kind,
            })
            scrap.action_validate()
            report = mo._step_nursery_cost_values()
            self.assertEqual(mo.step_nursery_useful_plants, report["useful"])
            self.assertAlmostEqual(mo.step_nursery_total_per_plant, report["unit_cost"], places=5)
            self.assertAlmostEqual(mo.step_nursery_material_per_plant, 256 / report["useful"], places=5)
            self.assertAlmostEqual(mo.step_nursery_abnormal_per_plant,
                                   -report["abnormal_cost"] / report["useful"], places=5)
            self.assertEqual(mo.step_nursery_actual_total, 256)
            self.assertEqual(sum(mo.move_raw_ids.stock_valuation_layer_ids.mapped("value")), -256)

    def test_tray_count_does_not_estimate_good_plants(self):
        mo = self._close_order("trays")
        self.assertFalse(mo.step_nursery_useful_plants)
        self.assertFalse(mo.step_nursery_total_per_plant)

    def test_cost_split_uses_recorded_allocations_once_and_skips_cancelled_work(self):
        mo = self.env["mrp.production"].new({})
        mo.workorder_ids = self.env["mrp.workorder"].new({
            "state": "done", "step_nursery_personnel_cost": 30, "step_nursery_machine_cost": 4,
            "step_nursery_other_cost": 6, "step_nursery_allocated_cost": 10,
        }) | self.env["mrp.workorder"].new({"state": "cancel", "step_nursery_personnel_cost": 500})
        values = {"useful": 10, "unit_cost": 8, "material_cost": 20, "overhead_cost": 20, "abnormal_cost": 0}
        with patch.object(type(mo), "_nursery_plant_cost_basis", return_value=values):
            mo._compute_nursery_plant_costs()
        self.assertEqual(mo.step_nursery_material_per_plant, 2)
        self.assertEqual(mo.step_nursery_personnel_per_plant, 3)
        self.assertEqual(mo.step_nursery_overhead_per_plant, 2)
        self.assertEqual(mo.step_nursery_machine_per_plant, .4)
        self.assertEqual(mo.step_nursery_other_per_plant, .6)
        self.assertEqual(mo.step_nursery_total_per_plant, 8)
