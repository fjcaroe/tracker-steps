from datetime import timedelta

from odoo import Command, fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestIrrigationDestinations(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env, company = cls.env, cls.env.company
        cls.warehouse = env["stock.warehouse"].search([("company_id", "=", company.id)], limit=1)
        cls.greenhouse, cls.other, cls.room = env["stock.location"].create([{
            "name": name, "location_id": cls.warehouse.lot_stock_id.id, "company_id": company.id,
            "usage": "internal", "step_nursery_tray_capacity": capacity,
        } for name, capacity in [("QA Nave A", 200), ("QA Nave B", 200), ("QA Sala", 0)]])
        cls.sector = env["step.agriculture.irrigation.sector"].create({
            "name": "QA Sector", "step_nursery_greenhouse_id": cls.greenhouse.id, "company_id": company.id,
        })
        cls.valve = env["step.agriculture.irrigation.valve"].create({
            "name": "QA Válvula", "sector_id": cls.sector.id,
        })
        cls.bench = env["stock.location"].create({
            "name": "QA Mesón", "location_id": cls.greenhouse.id, "company_id": company.id, "usage": "internal",
            "step_nursery_irrigation_sector_id": cls.sector.id, "step_nursery_irrigation_valve_id": cls.valve.id,
        })
        cls.app = env["step.agriculture.irrigation"].create({
            "name": "QA Preparación", "company_id": company.id, "step_nursery_fertigation": True,
            "step_nursery_prep_room_id": cls.room.id, "slo_riego": True,
        })

    def _destination(self, liters=100, **values):
        return self.env["step.agriculture.irrigation.schedule"].create({
            "irrigation_id": self.app.id, "step_nursery_greenhouse_id": self.greenhouse.id,
            "litros_riego": liters, **values,
        })

    def _register_water(self):
        env = self.env
        plant, seed, tray = env["product.product"].create([
            {"name": name, "is_storable": True} for name in ("QA Plantín", "QA Semilla", "QA Bandeja")
        ])
        species = env["step.especie"].create({
            "name": "QA Especie riego", "type_especie": "frutal", "group_especie": "baya",
        })
        season = env["step.temporada"].create({"name": "QA Temporada riego"})
        cycle = env["step.nursery.cycle"].create({
            "name": "QA Ciclo riego", "species_id": species.id, "season_id": season.id,
            "cycle_days": 35, "extra_pct": 10, "tray_id": tray.id, "cells_per_tray": 128,
        })
        center = env["mrp.workcenter"].create({"name": "QA Fertirriego", "company_id": env.company.id})
        bom = env["mrp.bom"].create({
            "product_tmpl_id": plant.product_tmpl_id.id, "product_qty": 1,
            "bom_line_ids": [Command.create({"product_id": seed.id, "product_qty": 1})],
            "operation_ids": [Command.create({"name": "Riego", "workcenter_id": center.id,
                                              "step_nursery_days": 2, "step_nursery_fertigation_stage": True})],
        })
        cycle.operation_ids = bom.operation_ids
        customer = env["res.partner"].create({"name": "QA Cliente riego"})
        sale = env["sale.order"].create({
            "partner_id": customer.id, "warehouse_id": self.warehouse.id,
            "commitment_date": fields.Datetime.now() + timedelta(days=42),
            "order_line": [Command.create({"product_id": plant.id, "product_uom_qty": 100, "price_unit": 100})],
        })
        plan = env["step.nursery.plan"].create({
            "sale_line_id": sale.order_line.id, "promised_at": sale.commitment_date,
            "cycle_id": cycle.id, "bom_id": bom.id, "greenhouse_id": self.greenhouse.id, "bench_id": self.bench.id,
        })
        sale.action_confirm()
        plan.action_create_production()
        plan.production_id.action_confirm()
        order = plan.production_id.workorder_ids.ensure_one()
        self.app.water_ids = [Command.create({
            "step_nursery_bench_id": self.bench.id, "step_nursery_workorder_id": order.id, "litros_de_agua": 100,
        })]
        return order

    def test_preparation_and_greenhouse_can_wait_for_orders(self):
        self.assertEqual(self.app.state, "status1")
        self.assertFalse(self.app.schedule_ids)
        farm = self.env["step.fundo"].create({"name": "QA Fundo de riego"})
        tank = self.env["step.machinery.implement"].create({"name": "QA Estanque", "fundo_id": farm.id, "is_bpa": True})
        self.app.write({"step_nursery_prep_room_id": False, "estanque_riego_id": tank.id, "litros_mezcla": 100})
        self.assertFalse(self.app.water_ids)
        with self.assertRaises(ValidationError):
            self.app.action_nursery_execute_irrigation()
        row = self._destination()
        self.assertFalse(row.sector_riego_id)
        self.assertEqual(self.app.step_nursery_planned_liters, 100)
        self.assertEqual(self.app.step_nursery_liters, 0)
        self.assertFalse(self.app.step_nursery_workorder_ids)
        self.assertFalse(self.app.step_nursery_material_move_ids)
        with self.assertRaises(ValidationError):
            self.app.action_nursery_execute_irrigation()
        self.assertEqual(self.app.state, "status1")

    def test_invalid_quantities_locations_and_access(self):
        for values in ({"liters": 0}, {"liters": -1}, {"step_nursery_greenhouse_id": self.room.id},
                       {"vlvula_id": self.valve.id},
                       {"step_nursery_greenhouse_id": self.other.id, "sector_riego_id": self.sector.id}):
            with self.subTest(values=values), self.assertRaises(ValidationError), self.cr.savepoint():
                self._destination(**values)
        other = self.env["res.company"].create({"name": "QA Empresa de riego"})
        foreign = self.env["stock.location"].create({
            "name": "QA Otra nave", "company_id": other.id, "usage": "internal", "step_nursery_tray_capacity": 100,
            "location_id": self.warehouse.view_location_id.location_id.id,
        })
        with self.assertRaises(UserError) as error, self.cr.savepoint():
            self._destination(step_nursery_greenhouse_id=foreign.id)
        self.assertIsInstance(error.exception, (AccessError, ValidationError))
        user = self.env["res.users"].with_context(no_reset_password=True).create({
            "name": "QA Usuario sin permisos de vivero", "login": "qa-no-irrigation-destinations",
            "company_id": self.env.company.id, "company_ids": [Command.set(self.env.company.ids)],
            "groups_id": [Command.set(self.env.ref("base.group_user").ids)],
        })
        row = self._destination()
        with self.assertRaises(AccessError):
            row.with_user(user).write({"litros_riego": 50})

    def test_match_each_water_line_once_and_freeze_destinations(self):
        row = self._destination(liters=90, sector_riego_id=self.sector.id, vlvula_id=self.valve.id)
        order = self._register_water()
        with self.assertRaises(ValidationError):
            self.app.action_nursery_execute_irrigation()
        row.litros_riego = 100
        broad = self._destination()
        with self.assertRaises(ValidationError):
            self.app.action_nursery_execute_irrigation()
        broad.step_nursery_excluded = True
        self.assertEqual(self.app.step_nursery_planned_liters, 100)
        self.app.litros_mezcla = 101
        with self.assertRaises(ValidationError):
            self.app.action_nursery_execute_irrigation()
        self.assertFalse(order.step_nursery_irrigation_event_ids)
        self.app.litros_mezcla = 100
        self.app.action_nursery_execute_irrigation()
        self.app.action_nursery_execute_irrigation()
        self.assertEqual(self.app.state, "status2")
        self.assertEqual(len(self.app.water_ids), 1)
        self.assertEqual(len(order.step_nursery_irrigation_event_ids), 1)
        self.assertEqual(order.step_nursery_irrigation_liters, 100)
        self.assertEqual(self.app.water_ids.step_nursery_sector_snapshot_id, self.sector)
        for operation in (lambda: row.write({"litros_riego": 25}), lambda: row.write({"irrigation_id": False}),
                          lambda: broad.write({"step_nursery_excluded": False}), self._destination, row.unlink):
            with self.assertRaises(ValidationError), self.cr.savepoint():
                operation()

    def test_ordinary_agricultural_schedules_remain_available(self):
        irrigation = self.env["step.agriculture.irrigation"].create({"name": "QA Jornada agrícola"})
        row = self.env["step.agriculture.irrigation.schedule"].create({"irrigation_id": irrigation.id})
        row.litros_riego = 2
        self.assertEqual(row.litros_riego, 2)
