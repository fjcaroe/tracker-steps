"""Exercise native purchase quantities and vendor bills without posting any bill."""

from odoo import Command, fields
from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestNurseryPurchaseButtons(TransactionCase):
    def _order(self, policy="purchase", nursery=True):
        self.env.company.step_nursery_company = nursery
        supplier = self.env["res.partner"].create({"name": "QA Proveedor de sustrato"})
        product = self.env["product.product"].create({
            "name": "QA Sustrato de vivero", "is_storable": True, "purchase_method": policy,
            "supplier_taxes_id": [Command.clear()],
        })
        order = self.env["purchase.order"].with_context(tracking_disable=True).create({
            "partner_id": supplier.id,
            "order_line": [Command.create({
                "product_id": product.id, "name": product.name, "product_qty": 10,
                "product_uom": product.uom_id.id, "date_planned": fields.Datetime.now(),
                "price_unit": 100, "taxes_id": [Command.clear()],
            })],
        })
        self.assertEqual(order.step_nursery_company, nursery)
        self._buttons(order, view=False, create=False)
        with self.assertRaises(UserError):
            order.action_view_nursery_bill()
        order.button_confirm()
        self.assertIn(order.state, ("purchase", "done"))
        return order

    def _buttons(self, order, *, view, create):
        self.assertEqual(order.step_nursery_can_view_bill, view)
        self.assertEqual(order.step_nursery_can_create_bill, create)

    def test_pending_receipt_has_no_bill_actions(self):
        order = self._order(policy="receive")
        self.assertEqual(order.order_line.qty_received, 0)
        self.assertEqual(order.order_line.qty_to_invoice, 0)
        self._buttons(order, view=False, create=False)

    def test_draft_bill_partial_balance_and_cancellation(self):
        order = self._order()
        self.assertEqual(order.invoice_status, "to invoice")
        self._buttons(order, view=False, create=True)
        order.action_create_invoice()
        bill = order.invoice_ids.ensure_one()
        self.assertEqual(bill.state, "draft")
        self.assertEqual(bill.move_type, "in_invoice")
        self.assertEqual(order.order_line.qty_to_invoice, 0)
        self._buttons(order, view=True, create=False)
        self.assertEqual(order.action_view_nursery_bill()["res_id"], bill.id)

        bill.invoice_line_ids.filtered("purchase_line_id").quantity = 4
        self.assertEqual(order.order_line.qty_to_invoice, 6)
        self._buttons(order, view=True, create=True)

        order.button_done()
        self.assertEqual(order.state, "done")
        self._buttons(order, view=True, create=True)

        bill.button_cancel()
        self.assertEqual(bill.state, "cancel")
        self.assertEqual(order.order_line.qty_to_invoice, 10)
        self._buttons(order, view=False, create=True)
        with self.assertRaises(UserError):
            order.action_view_nursery_bill()

    def test_non_nursery_keeps_native_actions(self):
        order = self._order(nursery=False)
        self.assertEqual(order.invoice_status, "to invoice")
        self._buttons(order, view=False, create=False)
        order.action_create_invoice()
        self.assertEqual(order.invoice_ids.state, "draft")
        self._buttons(order, view=False, create=False)
