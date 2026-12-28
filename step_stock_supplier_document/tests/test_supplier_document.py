from lxml import etree

from odoo.tests import tagged
from odoo.tests.common import TransactionCase


@tagged("post_install", "-at_install")
class TestSupplierDocument(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.warehouse = cls.env["stock.warehouse"].search([
            ("company_id", "=", cls.env.company.id),
        ], limit=1)
        cls.stock = cls.warehouse.lot_stock_id
        cls.destination = cls.env["stock.location"].create({
            "name": "T387 recepción interna de prueba",
            "location_id": cls.stock.id,
            "usage": "internal",
            "company_id": cls.env.company.id,
        })

    def make_picking(self, picking_type, source, destination):
        return self.env["stock.picking"].create({
            "picking_type_id": picking_type.id,
            "location_id": source.id,
            "location_dest_id": destination.id,
            "origin": "Documento origen de prueba",
        })

    def test_incoming_document_is_independent_of_origin(self):
        picking = self.make_picking(self.warehouse.in_type_id,
                                    self.env.ref("stock.stock_location_suppliers"), self.stock)
        self.assertFalse(picking.step_supplier_document)
        picking.step_supplier_document = "000123-G"
        self.assertEqual(picking.read(["step_supplier_document"])[0]["step_supplier_document"], "000123-G")
        self.assertEqual(picking.origin, "Documento origen de prueba")
        self.assertFalse(picking.copy().step_supplier_document)

    def test_internal_transfer_form_and_document(self):
        picking = self.make_picking(self.warehouse.int_type_id, self.stock, self.destination)
        picking.step_supplier_document = "F-000045"
        self.assertEqual(picking.step_supplier_document, "F-000045")
        form = self.env["stock.picking"].get_view(self.env.ref("stock.view_picking_form").id, "form")
        fields = etree.fromstring(form["arch"]).xpath("//sheet/group/group/field[@name='step_supplier_document']")
        self.assertEqual(len(fields), 1)
        self.assertEqual(fields[0].get("invisible"), "picking_type_code == 'outgoing'")
