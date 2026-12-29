from datetime import timedelta
from io import BytesIO
from zipfile import ZipFile

from lxml import html as lxml_html

from odoo import fields
from odoo.tests import tagged, TransactionCase
from odoo.exceptions import UserError

from ..ledger import InventoryLedger


@tagged("post_install", "-at_install")
class TestInventoryLedger(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.warehouse = cls.env["stock.warehouse"].search([("company_id", "=", cls.company.id)], limit=1)
        if not cls.warehouse:
            cls.warehouse = cls.env["stock.warehouse"].create({
                "name": "T388 QA Warehouse", "code": "T388", "company_id": cls.company.id,
            })
        cls.source = cls.warehouse.lot_stock_id
        cls.other = cls.env["stock.location"].create({
            "name": "T388 QA internal", "usage": "internal", "location_id": cls.warehouse.view_location_id.id,
            "company_id": cls.company.id,
        })
        cls.category = cls.env["product.category"].create({
            "name": "T388 QA Inventario", "property_cost_method": "average",
        })
        cls.product = cls.env["product.product"].create({
            "name": "T388 QA Libro", "is_storable": True, "categ_id": cls.category.id,
        })

    def _move(self, source, dest, quantity, price=None, partner=None, product=None):
        product = product or self.product
        values = {
            "name": "T388 QA stock", "product_id": product.id,
            "product_uom": product.uom_id.id, "product_uom_qty": quantity,
            "location_id": source.id, "location_dest_id": dest.id, "company_id": self.company.id,
        }
        if price is not None:
            values["price_unit"] = price
        if partner:
            values["partner_id"] = partner.id
        move = self.env["stock.move"].create(values)
        move._action_confirm()
        move.quantity = quantity
        move.picked = True
        move._action_done()
        return move

    def _wizard(self, **options):
        today = fields.Date.context_today(self.env["step.stock.inventory.ledger"])
        values = {"date_from": today - timedelta(days=1), "date_to": today + timedelta(days=1),
                  "product_ids": [(6, 0, self.product.ids)]}
        values.update(options)
        return self.env["step.stock.inventory.ledger"].create(values)

    def test_native_stock_transfer_revaluation_and_exports(self):
        supplier = self.env.ref("stock.stock_location_suppliers")
        customer = self.env.ref("stock.stock_location_customers")
        inbound = self._move(supplier, self.source, 10.0, 100.0)
        self.assertTrue(inbound.stock_valuation_layer_ids)
        transfer = self._move(self.source, self.other, 4.0)
        outbound = self._move(self.other, customer, 1.0)
        adjustment = self.env["stock.valuation.layer"].create({
            "product_id": self.product.id, "company_id": self.company.id, "quantity": 0,
            "value": 90, "unit_cost": 0, "description": "T388 QA ajuste de costo",
        })
        # Odoo sets create_date to the transaction timestamp. A single test
        # transaction would otherwise assign the same timestamp to all SVLs,
        # unlike this scenario with separately validated historical movements.
        now = fields.Datetime.now()
        for record, date in ((inbound.stock_valuation_layer_ids, now - timedelta(hours=4)),
                             (outbound.stock_valuation_layer_ids, now - timedelta(hours=2)),
                             (adjustment, now - timedelta(hours=1))):
            self.env.cr.execute(
                "UPDATE stock_valuation_layer SET create_date = %s WHERE id = ANY(%s)",
                (date, record.ids))
            record.invalidate_recordset(["create_date"])
        transfer.move_line_ids.write({"date": now - timedelta(hours=3)})
        layers = self.env["stock.valuation.layer"].search([
            ("company_id", "=", self.company.id), ("product_id", "=", self.product.id),
        ])
        native_qty, native_value = sum(layers.mapped("quantity")), sum(layers.mapped("value"))
        wizard = self._wizard(category_ids=[(6, 0, self.category.ids)])
        group, = wizard._report_data()
        self.assertAlmostEqual(group["qty"], native_qty)
        self.assertAlmostEqual(group["value"], native_value)
        self.assertEqual(group["qty"], 9)
        self.assertEqual(group["totals"]["qty_in"], 14)
        self.assertEqual(group["totals"]["qty_out"], 5)
        self.assertTrue(any(row["operation"] == "Ajuste de valoración" and row["val_in"] == 90
                            for row in group["rows"]))
        first, = self._wizard(location_ids=[(6, 0, self.source.ids)])._report_data()
        second, = self._wizard(location_ids=[(6, 0, self.other.ids)])._report_data()
        self.assertAlmostEqual(first["qty"], 6)
        self.assertAlmostEqual(second["qty"], 3)
        self.assertAlmostEqual(first["value"] + second["value"], native_value)
        self.assertAlmostEqual(first["value"], native_value * 6 / 9)
        self.assertAlmostEqual(second["value"], native_value * 3 / 9)
        both, = self._wizard(warehouse_ids=[(6, 0, self.warehouse.ids)])._report_data()
        self.assertAlmostEqual(both["value"], native_value)
        # Initial balance on a later period must carry every prior valuation.
        later = fields.Date.context_today(wizard) + timedelta(days=2)
        opening, = self._wizard(date_from=later, date_to=later)._report_data()
        self.assertEqual(len(opening["rows"]), 1)
        self.assertAlmostEqual(opening["rows"][0]["value"], native_value)
        with ZipFile(BytesIO(wizard._xlsx())) as book:
            self.assertIn("xl/worksheets/sheet1.xml", book.namelist())
            self.assertIn(b"Libro de existencias", book.read("xl/workbook.xml"))
        report = self.env.ref("step_stock_inventory_ledger.action_inventory_ledger_pdf")
        html, _ = report._render_qweb_html(report.report_name, wizard.ids)
        self.assertIn(b"T388 QA Libro", html)
        self.assertIn(b"Inventario inicial", html)

    def test_unlocated_adjustment_is_in_company_total(self):
        self.env["stock.valuation.layer"].create({
            "product_id": self.product.id, "company_id": self.company.id, "quantity": 0,
            "value": 15, "unit_cost": 0, "description": "T388 QA sin ubicación",
        })
        company_report, = self._wizard()._report_data()
        self.assertEqual(company_report["value"], 15)
        self.assertIn("Sin ubicación", company_report["rows"][-1]["origin"])
        location_report, = self._wizard(location_ids=[(6, 0, self.source.ids)])._report_data()
        self.assertEqual(location_report["value"], 0)

    def test_valuation_without_quantity_and_negative_inventory(self):
        ledger = InventoryLedger(lambda v: round(v, 2))
        ledger.apply_layer(0, 12.34, {})
        ledger.apply_layer(-2, -100, {3: 2})
        ledger.apply_transfer(3, 5, 1)
        ledger.apply_layer(5, 250, {3: 3, 5: 2})
        ledger.apply_layer(0, -7.89, {})
        self.assertAlmostEqual(ledger.balance(None)[0], 3)
        self.assertAlmostEqual(ledger.balance(None)[1], 154.45)
        self.assertAlmostEqual(sum(ledger.balance({loc})[1] for loc in (None, 3, 5)), 154.45)

    def test_product_and_company_scope(self):
        another = self.env["product.category"].create({"name": "T388 QA otra categoría"})
        wizard = self._wizard(category_ids=[(6, 0, another.ids)])
        with self.assertRaises(UserError):
            wizard._report_data()
        wizard = self._wizard()
        self.assertFalse(wizard.tray_only)
        if "step_nursery_returnable_tray" in self.product._fields:
            tray = self._wizard(tray_only=True)
            with self.assertRaises(UserError):
                tray._report_data()
            self.product.step_nursery_returnable_tray = True
            group, = tray._report_data()
            self.assertIn("T388 QA Libro", group["product"])

    def test_contact_statement_filters_movements_and_initial_balance(self):
        if "step_nursery_returnable_tray" not in self.product._fields:
            self.skipTest("Tray master is not installed in this environment")
        self.product.step_nursery_returnable_tray = True
        second, unrelated = self.env["product.product"].create([
            {"name": name, "is_storable": True, "categ_id": self.category.id,
             "step_nursery_returnable_tray": True}
            for name in ("T391 QA bandeja segunda", "T391 QA bandeja otro cliente")
        ])
        chosen, other, absent = self.env["res.partner"].create([
            {"name": name} for name in ("T391 QA cliente", "T391 QA otro cliente", "T391 QA sin movimientos")
        ])
        products = self.product | second | unrelated
        wizard = self._wizard(product_ids=[(6, 0, products.ids)], tray_only=True,
                              contact_statement=True, contact_id=chosen.id)
        start, _ = wizard._boundaries()
        supplier = self.env.ref("stock.stock_location_suppliers")
        customer = self.env.ref("stock.stock_location_customers")
        receipt = self._move(supplier, self.source, 10, 100)
        before = self._move(self.source, customer, 3, partner=chosen)
        outside = self._move(self.source, customer, 2, partner=other)
        returned = self._move(customer, self.source, 1, 100, partner=chosen)
        transfer = self._move(self.source, self.other, 2, partner=chosen)
        receipt_second = self._move(supplier, self.source, 8, 200, product=second)
        delivered_second = self._move(self.source, customer, 4, partner=chosen, product=second)
        receipt_unrelated = self._move(supplier, self.source, 6, 100, product=unrelated)
        self._move(self.source, customer, 1, partner=other, product=unrelated)

        # Separate native valuation timestamps for opening and current activity.
        for move, offset in ((receipt, -3), (before, -2), (outside, 1), (returned, 2),
                             (receipt_second, 0), (delivered_second, 4), (receipt_unrelated, 0)):
            layers = move.stock_valuation_layer_ids
            self.env.cr.execute("UPDATE stock_valuation_layer SET create_date=%s WHERE id=ANY(%s)",
                                (start + timedelta(hours=offset), layers.ids))
            layers.invalidate_recordset(["create_date"])
        transfer.move_line_ids.write({"date": start + timedelta(hours=3)})

        statement = {group["product"]: group for group in wizard._report_data()}
        self.assertEqual(set(statement), {self.product.display_name, second.display_name})
        first = statement[self.product.display_name]
        self.assertEqual(first["rows"][0]["qty"], -3)
        self.assertEqual(first["totals"]["qty_in"], 3)
        self.assertEqual(first["totals"]["qty_out"], 2)
        self.assertEqual(first["qty"], -2)
        self.assertEqual(statement[second.display_name]["qty"], -4)
        for group in statement.values():
            self.assertTrue(all(row["contact"] == chosen.display_name for row in group["rows"][1:]))
            self.assertAlmostEqual(group["value"], group["rows"][0]["value"]
                                   + group["totals"]["val_in"] - group["totals"]["val_out"])
        general = self._wizard(product_ids=[(6, 0, self.product.ids)], tray_only=True)
        company_group, = general._report_data()
        self.assertEqual(company_group["qty"], 6)
        self.assertTrue(any(row["contact"] == other.display_name for row in company_group["rows"]))
        with ZipFile(BytesIO(wizard._xlsx())) as book:
            self.assertIn(b"Cartola por cliente", book.read("xl/workbook.xml"))
            self.assertNotIn(other.display_name.encode(), book.read("xl/sharedStrings.xml"))
        report = self.env.ref("step_stock_inventory_ledger.action_inventory_ledger_pdf")
        html, _ = report._render_qweb_html(report.report_name, wizard.ids)
        self.assertIn(b"Cartola por cliente", html)
        self.assertIn(chosen.display_name.encode(), html)
        self.assertNotIn(other.display_name.encode(), html)
        # Cartola display precision applies to movements and each numeric total.
        document = lxml_html.fromstring(html)
        for table, group in zip(document.xpath("//table[.//td[contains(., 'Totales / saldo final')]]"),
                                wizard._report_data()):
            rows = table.xpath("./tbody/tr")
            columns = ("qty_in", "qty_out", "qty", "val_in", "val_out", "unit", "value", "average")
            for cells, item in zip((row.xpath("./td")[6:] for row in rows[:-1]), group["rows"]):
                for cell, column in zip(cells, columns):
                    value = item[column]
                    precision = 2 if column.startswith("qty") else 3 if column in ("unit", "average") else 0
                    self.assertEqual(cell.text_content().strip(), "" if value is None else f"{value:,.{precision}f}")
            totals = rows[-1].xpath("./td")[1:]
            self.assertEqual(len(totals), 8)
            for cell, column in zip(totals, columns):
                self.assertIn("text-align:right", cell.get("style"))
                value = group["totals"].get(column, group.get(column))
                precision = 2 if column.startswith("qty") else 0
                self.assertEqual(cell.text_content().strip(), "" if value is None else f"{value:,.{precision}f}")
        self.assertEqual(wizard._format_report_number("qty", 1234.5678), "1,234.57")
        self.assertEqual(wizard._format_report_number("value", -1234.5678), "-1,235")
        self.assertEqual(wizard._format_report_number("average", 1234.5678), "1,234.568")
        self.assertEqual(general._format_report_number("value", 1234.5678), "1,234.5678")
        with ZipFile(BytesIO(wizard._xlsx())) as book:
            namespace = {"x": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
            styles = lxml_html.etree.fromstring(book.read("xl/styles.xml"))
            formats = {node.get("numFmtId"): node.get("formatCode")
                       for node in styles.xpath("//x:numFmt", namespaces=namespace)}
            cell_formats = styles.xpath("//x:cellXfs/x:xf", namespaces=namespace)
            sheet = lxml_html.etree.fromstring(book.read("xl/worksheets/sheet1.xml"))
            for cell in sheet.xpath("//x:c[x:v and not(@t)]", namespaces=namespace):
                letter = cell.get("r")[0]
                if letter not in "GHIJKLMN":
                    continue
                style = cell_formats[int(cell.get("s"))]
                expected = ("#,##0.00;[Red](#,##0.00)" if letter in "GHI" else
                            "#,##0.000" if letter in "LN" else "#,##0;[Red](#,##0)")
                self.assertEqual(formats.get(style.get("numFmtId")), expected)
                self.assertEqual(style.xpath("./x:alignment/@horizontal", namespaces=namespace), ["right"])
        # Native PDF preparation must retain the UTF-8 layout. Without an
        # article wrapper wkhtmltopdf receives only a bare page fragment.
        bodies, record_ids, *_ = report._prepare_html(html, report_model=wizard._name)
        self.assertEqual(record_ids, wizard.ids)
        document = lxml_html.fromstring(str(bodies[0]))
        self.assertEqual(document.xpath("//meta[@charset]/@charset"), ["utf-8"])

        wizard.contact_id = absent
        self.assertFalse(wizard._report_data())
        wizard.contact_id = False
        with self.assertRaises(UserError):
            wizard._report_data()
