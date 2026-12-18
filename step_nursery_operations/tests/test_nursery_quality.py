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

    def test_rate_uses_inspected_plant_sample(self):
        line = self.env["step.nursery.quality.measurement"].create(self.values)
        self.assertEqual(line.product_id, self.product)
        self.assertEqual(line.total_plants, 96)
        self.assertTrue(line.has_failure_rate)
        self.assertAlmostEqual(line.failure_rate, 3 / 12)
        self.assertEqual(self.check.quality_state, "none")

    def test_tray_rate_changes_with_tray_sample_and_is_absent_without_sample(self):
        tray = self.env["uom.uom"].search([("step_quality_basis", "=", "tray")], limit=1)
        line = self.env["step.nursery.quality.measurement"].create(dict(
            self.values, measurement_uom_id=tray.id, sample_trays=5, failure_qty=1,
        ))
        self.assertAlmostEqual(line.failure_rate, 0.2)
        line.sample_trays = 10
        self.assertAlmostEqual(line.failure_rate, 0.1)
        line.write({"sample_trays": 0, "failure_qty": 0})
        self.assertFalse(line.has_failure_rate)

    def test_variables_are_limited_to_the_native_control_point(self):
        variables = self.env["step.nursery.quality.variable"]
        offered, other = variables.create([
            {"name": "Emergencia QA", "control_stage": "production"},
            {"name": "Vigor QA", "control_stage": "production"},
        ])
        self.check.point_id = self.env["quality.point"].create({
            "team_id": self.check.team_id.id, "company_id": self.env.company.id,
            "step_nursery_variable_ids": [(0, 0, {"variable_id": offered.id})],
        })
        measurement = self.env["step.nursery.quality.measurement"].create(dict(
            self.values, variable_id=offered.id,
        ))
        self.assertEqual(measurement.allowed_variable_ids, offered)
        with self.assertRaises(ValidationError), self.cr.savepoint():
            measurement.variable_id = other
        self.assertEqual(measurement.variable_id, offered)

    def test_configured_sample_alerts_without_waiting_for_final_count(self):
        variable = self.env["step.nursery.quality.variable"].create({"name": "QA Germinación", "control_stage": "production"})
        self.check.point_id = self.env["quality.point"].create({
            "team_id": self.check.team_id.id, "company_id": self.env.company.id,
            "step_nursery_variable_ids": [(0, 0, {"variable_id": variable.id, "acceptance_rate": .85,
                                                 "lot_sample_rate": .05, "step_nursery_loss_count": True})],
        })
        line = self.env["step.nursery.quality.measurement"].create(dict(self.values, variable_id=variable.id))
        self.assertTrue(line.step_nursery_under_standard)
        self.assertAlmostEqual(line.step_nursery_sample_coverage, 12 / 96)
        alerts = self.env["quality.alert"].search([("step_nursery_measurement_id", "=", line.id)])
        self.assertEqual(len(alerts), 1)
        line.failure_qty = 4
        self.assertEqual(self.env["quality.alert"].search_count([("step_nursery_measurement_id", "=", line.id)]), 1)

    def test_development_mortality_is_measured_separately(self):
        env = self.env
        center = env["mrp.workcenter"].create({"name": "QA Invernadero", "company_id": env.company.id})
        recipe = env["mrp.bom"].create({"product_tmpl_id": self.product.product_tmpl_id.id})
        operation = env["mrp.routing.workcenter"].create({
            "name": "Desarrollo y registro", "workcenter_id": center.id, "bom_id": recipe.id,
        })
        workorder = env["mrp.workorder"].create({
            "name": operation.name, "production_id": self.mo.id, "product_uom_id": self.product.uom_id.id,
            "workcenter_id": center.id, "operation_id": operation.id,
        })
        self.check.workorder_id = workorder
        line = env["step.nursery.quality.measurement"].create(self.values)
        self.assertTrue(line.step_nursery_mortality_available)
        self.assertFalse(line.step_nursery_mortality_recorded)
        line.write({"step_nursery_mortality_recorded": True, "step_nursery_dead_plants": 1})
        self.assertEqual(line.failure_qty, 3)
        with self.assertRaises(ValidationError), self.cr.savepoint():
            line.step_nursery_dead_plants = 4

    def test_rejects_invalid_sample(self):
        with self.assertRaises(ValidationError), self.cr.savepoint():
            self.env["step.nursery.quality.measurement"].create(dict(self.values, failure_qty=13))

    def test_unknown_weight_denominator_is_absent(self):
        kg = self.env.ref("uom.product_uom_kgm")
        line = self.env["step.nursery.quality.measurement"].create(dict(self.values, measurement_uom_id=kg.id))
        self.assertFalse(line.has_failure_rate)
        self.assertEqual(line.measurement_uom_id, kg)
