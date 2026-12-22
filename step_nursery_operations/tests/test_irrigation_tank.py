from psycopg2 import IntegrityError

from odoo import Command
from odoo.exceptions import UserError, ValidationError
from odoo.tests import TransactionCase, tagged
from odoo.tools import mute_logger


@tagged("post_install", "-at_install")
class TestNurseryTank(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env.user.write({"groups_id": [Command.link(cls.env.ref(group).id) for group in (
            "step_nursery_operations.group_nursery_operator", "stock.group_stock_user",
            "stock.group_stock_multi_locations", "stock.group_production_lot",
        )]})
        cls.company = cls.env.company
        cls.warehouse = cls.env["stock.warehouse"].search([("company_id", "=", cls.company.id)], limit=1)
        cls.warehouse.int_type_id.active = True
        cls.store = cls.warehouse.lot_stock_id
        cls.farm = cls.env["step.fundo"].create({"name": "QA Vivero", "company_id": cls.company.id})
        cls.tank = cls.env["step.machinery.implement"].create({
            "name": "QA Estanque A", "company_id": cls.company.id, "fundo_id": cls.farm.id, "is_bpa": True,
        })
        cls.location = cls.env["stock.location"].create({
            "name": "QA Carga A", "company_id": cls.company.id, "usage": "internal",
            "location_id": cls.warehouse.view_location_id.id, "step_nursery_tank_id": cls.tank.id,
        })

    def test_internal_load_is_a_single_manual_transfer_with_lots(self):
        action = self.location.action_nursery_tank_load()
        self.assertEqual(action["res_model"], "stock.picking")
        picking = self.env["stock.picking"].browse(action["res_id"])
        self.assertEqual(self.location.action_nursery_tank_load()["res_id"], picking.id)
        self.assertEqual(picking.state, "draft")
        self.assertFalse(picking.move_ids)
        self.assertEqual(picking.picking_type_code, "internal")
        self.assertEqual(picking.location_id, self.store)
        self.assertEqual(picking.location_dest_id, self.location)
        self.assertEqual(picking.step_nursery_load_tank_id, self.tank)
        self.assertIn(picking, self.env["stock.picking"].search(self.location.action_nursery_tank_transfers()["domain"]))

        kg = self.env.ref("uom.product_uom_kgm")
        quants = self.env["stock.quant"]
        stock = self.location.action_nursery_tank_stock()["domain"]
        lots = self.env["stock.lot"]
        for name, qty in (("QA Insumo A", 2), ("QA Insumo B", 3)):
            product = self.env["product.product"].create({
                "name": name, "is_storable": True, "is_bpa": True, "tracking": "lot",
                "uom_id": kg.id, "uom_po_id": kg.id,
            })
            lot = self.env["stock.lot"].create({
                "name": name, "company_id": self.company.id, "product_id": product.id,
            })
            lots |= lot
            quants._update_available_quantity(product, self.store, qty, lot_id=lot)
            self.env["stock.move"].create({
                "name": name, "product_id": product.id, "product_uom": kg.id, "product_uom_qty": qty,
                "company_id": self.company.id, "picking_id": picking.id,
                "location_id": self.store.id, "location_dest_id": self.location.id,
            })
        picking.action_confirm()
        picking.action_assign()
        self.assertFalse(quants.search(stock))
        self.assertEqual(picking.move_line_ids.lot_id, lots)
        picking.move_ids.picked = True
        picking.button_validate()
        self.assertEqual(picking.state, "done")
        self.assertFalse(picking.move_ids.raw_material_production_id)
        self.assertFalse(picking.move_ids.workorder_id)
        self.assertEqual(quants.search(stock).lot_id, lots)
        self.assertEqual(sorted(quants.search(stock).mapped("quantity")), [2, 3])
        with self.assertRaises(ValidationError), self.cr.savepoint():
            self.location.step_nursery_tank_id = False

    def test_tank_scope_and_unique_link(self):
        values = {
            "name": "QA Segundo estanque", "usage": "internal", "company_id": self.company.id,
            "location_id": self.warehouse.view_location_id.id, "step_nursery_tank_id": self.tank.id,
        }
        with mute_logger("odoo.sql_db"), self.assertRaises(IntegrityError), self.cr.savepoint():
            self.env["stock.location"].create(values)
        other = self.env["step.machinery.implement"].create({
            "name": "QA Implemento", "company_id": self.company.id, "fundo_id": self.farm.id,
        })
        values["step_nursery_tank_id"] = other.id
        with self.assertRaises(ValidationError), self.cr.savepoint():
            self.env["stock.location"].create(values)
        other.is_bpa = True
        with self.assertRaises(ValidationError), self.cr.savepoint():
            self.env["stock.location"].create(dict(values, location_id=self.store.id))

    def test_load_must_stay_internal_and_target_original_tank(self):
        picking = self.env["stock.picking"].browse(self.location.action_nursery_tank_load()["res_id"])
        with self.assertRaises(ValidationError), self.cr.savepoint():
            picking.location_dest_id = self.store
        with self.assertRaises(ValidationError), self.cr.savepoint():
            picking.location_id = self.location

    def _ready_load(self, owner=None, consigned=False):
        product = self.env["product.product"].create({
            "name": "QA Carga protegida", "is_storable": True, "is_bpa": True,
        })
        if consigned:
            product.categ_id = self.env["product.category"].create({
                "name": "QA Custodia", "step_nursery_consigned_seed": True,
            })
        picking = self.env["stock.picking"].browse(self.location.action_nursery_tank_load()["res_id"])
        self.env["stock.quant"]._update_available_quantity(product, self.store, 1, owner_id=owner)
        move = self.env["stock.move"].create({
            "name": product.name, "product_id": product.id, "product_uom": product.uom_id.id,
            "product_uom_qty": 1, "company_id": self.company.id, "picking_id": picking.id,
            "location_id": self.store.id, "location_dest_id": self.location.id,
            "restrict_partner_id": owner.id if owner else False,
        })
        picking.action_confirm()
        picking.action_assign()
        self.assertEqual(move.quantity, 1)
        move.picked = True
        return picking

    def _assert_load_blocked(self, picking, message):
        with self.assertRaisesRegex(ValidationError, message), self.cr.savepoint():
            picking._action_done()
        self.assertNotEqual(picking.state, "done")
        self.assertFalse(self.env["stock.quant"].search(self.location.action_nursery_tank_stock()["domain"]))

    def test_load_rejects_external_owner(self):
        owner = self.env["res.partner"].create({"name": "QA Dueño externo"})
        picking = self._ready_load(owner=owner)
        self.assertEqual(picking.move_line_ids.owner_id, owner)
        self._assert_load_blocked(picking, "terceros|propietario")

    def test_load_rejects_consigned_category(self):
        self._assert_load_blocked(self._ready_load(consigned=True), "custodia")

    def test_load_rejects_destination_package(self):
        picking = self._ready_load()
        picking.move_line_ids.result_package_id = self.env["stock.quant.package"].create({})
        self._assert_load_blocked(picking, "paquete de destino")

    def test_recheck_archived_locations_and_partial_transfers(self):
        picking = self.env["stock.picking"].browse(self.location.action_nursery_tank_load()["res_id"])
        backorder = picking.copy({"backorder_id": picking.id})
        self.assertEqual(backorder.step_nursery_load_tank_id, self.tank)
        source = self.env["stock.location"].create({
            "name": "QA Origen desactivado", "company_id": self.company.id, "usage": "internal",
            "location_id": self.store.id,
        })
        backorder.location_id = source
        source.active = False
        with self.assertRaises(ValidationError):
            backorder._check_nursery_load_route()
        self.location.active = False
        with self.assertRaises(ValidationError):
            picking._check_nursery_load_route()
        with self.assertRaises(UserError):
            self.location.action_nursery_tank_load()
