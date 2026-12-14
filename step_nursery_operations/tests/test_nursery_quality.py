from odoo.exceptions import ValidationError
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestNurseryQuality(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        env.company.step_nursery_company = True
        cls.product = env["product.product"].create({"name": "Plantín QA"})
        cls.labor = env["product.template"].create({"name": "Inspección QA", "is_labor": True})
        cls.mo = env["mrp.production"].create({
            "product_id": cls.product.id, "product_qty": 96,
            "product_uom_id": cls.product.uom_id.id,
        })
        team = env["quality.alert.team"].create({"name": "Vivero QA", "company_id": env.company.id})
        cls.check = env["quality.check"].create({
            "team_id": team.id, "company_id": env.company.id, "production_id": cls.mo.id,
            "product_id": cls.product.id, "test_type_id": env.ref("quality_control.test_type_passfail").id,
        })
        cls.unit = env["uom.uom"].search([("step_quality_basis", "=", "plant")], limit=1)
        cls.values = {"check_id": cls.check.id, "labor_id": cls.labor.id, "sample_plants": 12,
                      "measurement_uom_id": cls.unit.id, "failure_qty": 3}

    def test_rate_uses_order_total(self):
        line = self.env["step.nursery.quality.measurement"].create(self.values)
        self.assertEqual(line.product_id, self.product)
        self.assertEqual(line.total_plants, 96)
        self.assertTrue(line.has_failure_rate)
        self.assertAlmostEqual(line.failure_rate, 3 / 96)
        self.assertEqual(self.check.quality_state, "none")

    def test_rejects_invalid_sample(self):
        with self.assertRaises(ValidationError), self.cr.savepoint():
            self.env["step.nursery.quality.measurement"].create(dict(self.values, failure_qty=13))

    def test_unknown_weight_denominator_is_absent(self):
        kg = self.env.ref("uom.product_uom_kgm")
        line = self.env["step.nursery.quality.measurement"].create(dict(self.values, measurement_uom_id=kg.id))
        self.assertFalse(line.has_failure_rate)
        self.assertEqual(line.measurement_uom_id, kg)
