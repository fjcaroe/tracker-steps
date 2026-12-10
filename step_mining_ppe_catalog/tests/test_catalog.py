from lxml import etree

from odoo import Command
from odoo.exceptions import ValidationError
from odoo.tests import Form, TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestPpeCatalog(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.group = cls.env["step.ppe.group"].create({"name": "T306 Casco", "protection": "Cabeza"})
        cls.equipment = cls.env["product.template"].create({
            "name": "T306 Casco", "step_epp": True, "step_ppe_group_id": cls.group.id,
        })
        cls.variant = cls.equipment.product_variant_id
        cls.job = cls.env["hr.job"].create({"name": "T306 Chofer", "company_id": cls.env.company.id})
        cls.task = cls.env["product.template"].create({
            "name": "T307 Traslado", "type": "service", "is_labor": True, "grupo_labor": "manten",
            "step_mining_task": True,
        })

    def test_job_form_assigns_native_variant(self):
        with Form(self.job) as form:
            with form.step_job_ppe_line_ids.new() as line:
                line.product_id = self.variant
                line.quantity = 2
        assigned = self.job.step_job_ppe_line_ids
        self.assertEqual(assigned.product_id, self.variant)
        self.assertEqual(assigned.uom_id, self.variant.uom_id)
        self.assertEqual(assigned.quantity, 2)
        self.assertEqual(assigned.protection, "Cabeza")
        self.group.protection = "Cabeza y rostro"
        self.assertEqual(assigned.protection, "Cabeza y rostro")

    def test_mining_task_form_uses_same_catalog(self):
        with Form(self.task) as form:
            with form.step_task_ppe_line_ids.new() as line:
                line.product_id = self.variant
                line.quantity = 1.5
        self.assertEqual(self.task.step_task_ppe_line_ids.product_id, self.variant)
        self.assertEqual(self.task.step_task_ppe_line_ids.quantity, 1.5)
        self.assertEqual(self.task.step_task_ppe_line_ids.protection, "Cabeza")

        view = etree.fromstring(self.task.get_view(view_type="form")["arch"].encode())
        for name in ("agricola", "bpa"):
            restriction = view.xpath(f"//page[@name='{name}']")[0].get("invisible")
            self.assertIn("step_mining_task", restriction)
        self.assertTrue(view.xpath("//page[@name='step_mining']/group/field[@name='service_machinery_id']"))
        self.assertTrue(view.xpath("//page[@name='step_ppe']//field[@name='step_epp']"))
        self.assertFalse(view.xpath("//page[@name='bpa']//field[@name='step_epp']"))

    def test_validation_protects_existing_assignments(self):
        for values in ({"product_id": self.task.product_variant_id.id}, {"quantity": 0}):
            with self.assertRaises(ValidationError), self.cr.savepoint():
                self.job.write({"step_job_ppe_line_ids": [Command.create({
                    "product_id": self.variant.id, "quantity": 1, **values,
                })]})
        self.job.write({"step_job_ppe_line_ids": [Command.create({"product_id": self.variant.id})]})
        with self.assertRaises(ValidationError):
            self.equipment.step_epp = False
        with self.assertRaises(ValidationError), self.cr.savepoint():
            self.env["step.task.ppe.line"].create({"task_id": self.equipment.id, "product_id": self.variant.id})

    def test_legacy_protection_retained_until_group_assigned(self):
        self.equipment.write({"step_ppe_group_id": False, "step_proteje": "Protección histórica"})
        self.assertEqual(self.equipment.step_ppe_protection, "Protección histórica")
        self.equipment.step_ppe_group_id = self.group
        self.assertEqual(self.equipment.step_ppe_protection, "Cabeza")
        self.assertEqual(self.equipment.step_proteje, "Protección histórica")
