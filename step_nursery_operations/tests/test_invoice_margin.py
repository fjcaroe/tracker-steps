from odoo import Command, fields
from odoo.tests import TransactionCase, tagged

from ..invoice_margin import _split_cost


@tagged("post_install", "-at_install")
class TestNurseryInvoiceMargin(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        env.user.write({"groups_id": [Command.link(env.ref(group).id) for group in (
            "account.group_account_user", "step_nursery_operations.group_nursery_operator",
            "stock.group_stock_user", "sales_team.group_sale_salesman",
        )]})
        cls.company = env.company
        cls.company.write({"step_nursery_company": True, "anglo_saxon_accounting": False})
        cls.income, receivable = env["account.account"].create([
            {"name": "QA Ingreso vivero", "code": "98765440", "account_type": "income",
             "company_ids": [Command.set(cls.company.ids)]},
            {"name": "QA Cobro vivero", "code": "98765441", "account_type": "asset_receivable",
             "reconcile": True, "company_ids": [Command.set(cls.company.ids)]},
        ])
        cls.customer = env["res.partner"].create({
            "name": "QA Cliente margen", "property_account_receivable_id": receivable.id,
        })
        journal_vals = {
            "name": "QA Margen facturado", "code": "QAMRG", "type": "sale", "company_id": cls.company.id,
        }
        if "l10n_latam_use_documents" in env["account.journal"]._fields:
            journal_vals["l10n_latam_use_documents"] = False
        cls.journal = env["account.journal"].create(journal_vals)
        # La salida genera capas de valoración sin contabilizar el costo en la factura.
        category = env["product.category"].create({
            "name": "QA Margen vivero", "property_cost_method": "standard", "property_valuation": "manual_periodic",
        })
        kg = env.ref("uom.product_uom_kgm")
        cls.product = env["product.product"].create({
            "name": "QA Producto por kilo", "is_storable": True, "categ_id": category.id,
            "uom_id": kg.id, "uom_po_id": kg.id, "standard_price": 2, "invoice_policy": "delivery",
            "property_account_income_id": cls.income.id, "taxes_id": [Command.clear()],
        })
        warehouse = env["stock.warehouse"].search([
            ("company_id", "=", cls.company.id), ("delivery_steps", "=", "ship_only"),
        ], limit=1) or env["stock.warehouse"].create({
            "name": "QA Salida vivero", "code": "QAMRG", "company_id": cls.company.id,
        })
        order = env["sale.order"].create({
            "partner_id": cls.customer.id, "warehouse_id": warehouse.id, "company_id": cls.company.id,
            "order_line": [Command.create({
                "product_id": cls.product.id, "product_uom": kg.id, "product_uom_qty": 100, "price_unit": 4,
            })],
        })
        order.action_confirm()
        cls.sale_line = order.order_line
        cls.delivery = order.picking_ids.filtered(lambda p: p.picking_type_code == "outgoing").ensure_one()
        # Use the source selected by the delivery route, which can differ from
        # the warehouse stock location. The fixture product has no prior stock.
        move = cls.delivery.move_ids.filtered(lambda m: m.sale_line_id == cls.sale_line).ensure_one()
        if (move.company_id != cls.company or move.location_id.usage != "internal"
                or (move.location_id.company_id and move.location_id.company_id != cls.company)):
            raise AssertionError("La salida debe partir de una ubicación interna de la empresa de prueba.")
        cls.source = move.location_id
        env["stock.quant"].with_company(cls.company)._update_available_quantity(cls.product, cls.source, 100)
        cls.delivery.action_assign()
        # A reservation can be manual. Record the actual 100 kg before marking
        # the transfer as picked, reusing the reserved detail when available.
        if move.move_line_ids:
            move.quantity = move.product_uom_qty
        else:
            env["stock.move.line"].with_company(cls.company).create({
                "move_id": move.id, "picking_id": cls.delivery.id, "company_id": cls.company.id,
                "product_id": cls.product.id, "product_uom_id": kg.id, "quantity": 100, "picked": True,
                "location_id": cls.source.id, "location_dest_id": move.location_dest_id.id,
            })
        move.picked = True
        cls.delivery.button_validate()

    def _invoice(self, quantity, *, linked=True, refund_of=None, extra_items=()):
        move = self.env["account.move"].create({
            "move_type": "out_refund" if refund_of else "out_invoice",
            "reversed_entry_id": refund_of.id if refund_of else False,
            "partner_id": self.customer.id, "company_id": self.company.id,
            "journal_id": self.journal.id, "invoice_date": fields.Date.today(),
            "invoice_line_ids": [Command.create({
                "product_id": self.product.id, "quantity": quantity, "product_uom_id": self.product.uom_id.id,
                "price_unit": self.sale_line.price_unit, "account_id": self.income.id,
                "sale_line_ids": [Command.link(self.sale_line.id)] if linked else [], "tax_ids": [Command.clear()],
            }), *extra_items],
        })
        move.action_post()
        self.assertEqual(move.state, "posted")
        self.assertFalse(move.line_ids.filtered(lambda line: line.display_type == "cogs"))
        return move

    def _assert_margin(self, invoice, status, net, cost):
        line = invoice.invoice_line_ids.ensure_one()
        self.assertEqual(invoice.step_nursery_invoice_items, line)
        self.assertEqual(line.step_nursery_delivery_ids, self.delivery)
        for record in (invoice, line):
            self.assertEqual(record.step_nursery_cost_status, status)
            self.assertAlmostEqual(record.step_nursery_net_sales, net)
            self.assertAlmostEqual(record.step_nursery_sales_cost, cost)
            self.assertAlmostEqual(record.step_nursery_invoice_profit, net - cost)
        self.assertAlmostEqual(invoice.step_nursery_invoice_margin, 50)

    def _assert_incomplete(self, invoice, net):
        for record in (invoice, invoice.invoice_line_ids):
            self.assertEqual(record.step_nursery_cost_status, "incomplete")
            self.assertTrue(record.step_nursery_cost_reason)
            self.assertAlmostEqual(record.step_nursery_net_sales, net)
        self.assertFalse(invoice.step_nursery_invoice_margin)
        self.assertFalse(invoice.step_nursery_invoice_profit)

    def test_full_invoice_uses_delivered_value(self):
        self.assertEqual(self.delivery.state, "done")
        self.assertEqual(self.delivery.move_line_ids.location_id, self.source)
        self.assertEqual(self.delivery.move_line_ids.company_id, self.company)
        self.assertAlmostEqual(sum(self.delivery.move_line_ids.mapped("quantity_product_uom")), 100)
        remaining = self.env["stock.quant"]._get_available_quantity(
            self.product, self.source, strict=True, allow_negative=True)
        self.assertAlmostEqual(remaining, 0)
        self.assertAlmostEqual(self.sale_line.qty_delivered, 100)
        self.assertAlmostEqual(sum(self.delivery.move_ids.stock_valuation_layer_ids.mapped("value")), -200)
        invoice = self._invoice(100)
        self._assert_margin(invoice, "valued", 400, 200)
        for action, view in (
            (invoice.action_nursery_view_costs(), "step_nursery_operations.view_nursery_invoice_margin_form"),
            (invoice.action_nursery_original_invoice(), "account.view_move_form"),
        ):
            self.assertEqual(action["res_model"], "account.move")
            self.assertEqual(action["res_id"], invoice.id)
            self.assertEqual(action["views"][0], (self.env.ref(view).id, "form"))

    def test_two_partial_invoices_share_the_single_delivery(self):
        first = self._invoice(40)
        second = self._invoice(60)
        self._assert_margin(first, "allocated", 160, 80)
        self._assert_margin(second, "allocated", 240, 120)
        self.assertAlmostEqual(first.step_nursery_sales_cost + second.step_nursery_sales_cost, 200)

    def test_unlinked_line_cannot_use_an_unrelated_delivery(self):
        invoice = self._invoice(100, linked=False)
        self._assert_incomplete(invoice, 400)
        self.assertFalse(invoice.invoice_line_ids.step_nursery_delivery_ids)

    def test_billed_quantity_exceeds_delivered_quantity(self):
        self._assert_incomplete(self._invoice(101), 404)

    def test_partial_invoices_together_exceed_the_delivery(self):
        first = self._invoice(60)
        self._assert_margin(first, "allocated", 240, 120)
        self._assert_incomplete(self._invoice(50), 200)
        self._assert_incomplete(first, 240)

    def test_refund_without_stock_return_has_no_inferred_cost(self):
        invoice = self._invoice(100)
        refund = self._invoice(10, refund_of=invoice)
        self.assertAlmostEqual(self.sale_line.qty_delivered, 100)
        self._assert_incomplete(refund, -40)

    def test_rounding_and_overbilling_do_not_create_cost(self):
        self.assertEqual(_split_cost(100, 3, [1, 1, 1], round, 1), [33, 34, 33])
        self.assertEqual(_split_cost(-100, 3, [1, 1, 1], round, 1), [-33, -34, -33])
        self.assertFalse(_split_cost(200, 100, [50, 50.1], round, 1))
        self.assertFalse(_split_cost(200, 100, [100, -1], round, 1))

    def test_missing_cost_in_one_item_withholds_document_margin(self):
        invoice = self._invoice(100, extra_items=[Command.create({
            "name": "QA Servicio sin costo asociado", "quantity": 1, "price_unit": 20,
            "account_id": self.income.id, "tax_ids": [Command.clear()],
        })])
        self.assertEqual(invoice.step_nursery_cost_status, "incomplete")
        self.assertEqual(invoice.step_nursery_net_sales, 420)
        self.assertFalse(invoice.step_nursery_invoice_profit)
        self.assertEqual(invoice.step_nursery_invoice_items.filtered("product_id").step_nursery_sales_cost, 200)
