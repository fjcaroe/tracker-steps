from datetime import timedelta

from odoo import Command, fields
from odoo.exceptions import ValidationError
from odoo.tests import TransactionCase, tagged

from ..fertigation import _EXECUTE


@tagged("post_install", "-at_install")
class TestIrrigationBalance(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env.user.write({"groups_id": [
            Command.link(cls.env.ref("step_nursery_operations.group_nursery_operator").id),
            Command.link(cls.env.ref("stock.group_stock_user").id),
        ]})
        cls.kg = cls.env.ref("uom.product_uom_kgm")
        cls.product = cls.env["product.product"].create({
            "name": "QA Fertilizante de sala", "is_storable": True, "is_bpa": True,
            "uom_id": cls.kg.id, "uom_po_id": cls.kg.id,
        })
        warehouse = cls.env["stock.warehouse"].search([("company_id", "=", cls.env.company.id)], limit=1)
        cls.room, cls.store = cls.env["stock.location"].create([{
            "name": name, "usage": "internal", "company_id": cls.env.company.id,
            "location_id": warehouse.lot_stock_id.id,
        } for name in ("QA Sala de riego", "QA Bodega de insumos")])
        cls.production, cls.adjustment = cls.env["stock.location"].create([
            {"name": "QA Producción", "usage": "production", "company_id": cls.env.company.id},
            {"name": "QA Ajustes", "usage": "inventory", "company_id": cls.env.company.id},
        ])
        cls.env["stock.quant"]._update_available_quantity(cls.product, cls.store, 20)

    def _balance(self, **values):
        return self.env["step.nursery.irrigation.balance"].new({
            "company_id": self.env.company.id, "location_id": self.room.id, "product_id": self.product.id,
            "date_from": fields.Datetime.now() - timedelta(days=1), "date_to": fields.Datetime.now(),
            "opening_qty": 4, "closing_qty": 2, "confirmed": True, **values,
        })

    def _move(self, source, dest, qty, unit=None, **values):
        unit = unit or self.kg
        move = self.env["stock.move"].create({
            "name": "QA Movimiento de sala", "company_id": self.env.company.id, "product_id": self.product.id,
            "product_uom": unit.id, "product_uom_qty": qty, "location_id": source.id,
            "location_dest_id": dest.id, **values,
        })
        move._action_confirm(merge=False)
        move.quantity = qty
        move.picked = True
        return move

    def test_difference_is_only_a_reading(self):
        domain = [("product_id", "=", self.product.id)]
        before = self.env["stock.move"].search(domain)
        balance = self._balance()
        self.assertEqual(balance.difference, 2)
        self.assertFalse(balance.line_ids)
        self.assertEqual(self._balance(closing_qty=5).difference, -1)
        self.assertFalse(self._balance(confirmed=False).difference)
        self.assertEqual(self.env["stock.move"].search(domain), before)
        with self.assertRaises(ValidationError):
            self._balance(opening_qty=-1)._movement_lines()

    def test_received_and_already_applied_counted_once(self):
        self._move(self.store, self.room, 1500, self.env.ref("uom.product_uom_gram"))._action_done()
        applied = fields.Datetime.now() - timedelta(hours=1)
        irrigation = self.env["step.agriculture.irrigation"].create({
            "name": "QA Aplicación registrada", "step_nursery_fertigation": True,
            "step_nursery_applied_at": applied, "slo_riego": False,
        })
        # Fixture for an executed application whose consumption has not yet
        # been posted by manufacturing. The execution itself is tested separately.
        irrigation.with_context(nursery_fertigation_execution=_EXECUTE).write({"state": "status2"})
        use = self._move(self.room, self.production, 1,
                         step_nursery_irrigation_id=irrigation.id)
        balance = self._balance()
        self.assertEqual(balance.incoming_qty, 1.5)
        self.assertEqual(balance.applied_qty, 1)
        self.assertEqual(balance.pending_qty, 1)
        self.assertEqual(balance.difference, 2.5)
        self.assertEqual(len(balance.line_ids), 2)
        use._action_done()
        posted = self._balance()
        self.assertEqual(posted.applied_qty, 1)
        self.assertEqual(posted.pending_qty, 0)
        self.assertEqual(posted.difference, 2.5)
        self.assertEqual(self._balance(date_from=applied).applied_qty, 0)
        self.assertEqual(self._balance(date_to=applied).applied_qty, 1)

    def test_registered_usage_stays_in_original_period_after_closing(self):
        applied = fields.Datetime.now() - timedelta(hours=1)
        for method in ("pump", "irrigation"):
            self._move(self.room, self.production, 1, step_nursery_manual_method=method,
                       step_nursery_manual_at=applied)
        balance = self._balance(date_to=applied)
        self.assertEqual(balance.applied_qty, 2)
        self.assertEqual(balance.pending_qty, 2)
        self.assertEqual(balance.difference, 0)
        balance.line_ids.move_id._action_done()
        posted = self._balance()
        self.assertEqual(posted.applied_qty, 2)
        self.assertEqual(posted.outgoing_qty, 0)
        self.assertEqual(posted.pending_qty, 0)
        self.assertEqual(posted.difference, 0)
        self.assertFalse(self._balance(date_from=applied).line_ids)

    def test_inventory_adjustments_are_separate_from_other_exits(self):
        self._move(self.adjustment, self.room, 3, is_inventory=True)._action_done()
        self._move(self.room, self.adjustment, 1, is_inventory=True)._action_done()
        self._move(self.room, self.store, 1)._action_done()
        balance = self._balance()
        self.assertEqual(balance.incoming_qty, 0)
        self.assertEqual(balance.outgoing_qty, 1)
        self.assertEqual(balance.adjustment_in, 3)
        self.assertEqual(balance.adjustment_out, 1)
        self.assertEqual(balance.difference, 1)

    def test_lot_must_match_the_selected_product(self):
        tracked = self.env["product.product"].create({
            "name": "QA Insumo por lote", "is_storable": True, "tracking": "lot", "is_bpa": True,
        })
        lot = self.env["stock.lot"].create({
            "name": "QA Sala 01", "company_id": self.env.company.id, "product_id": tracked.id,
        })
        with self.assertRaises(ValidationError):
            self._balance(product_id=tracked.id)._movement_lines()
        with self.assertRaises(ValidationError):
            self._balance(lot_id=lot.id)._movement_lines()
        valid = self._balance(product_id=tracked.id, lot_id=lot.id)
        self.assertEqual(valid.difference, 2)
