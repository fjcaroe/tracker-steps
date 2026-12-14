from odoo.exceptions import ValidationError
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestNurseryMachinery(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.company.step_maq_nursery_enabled = True
        brand = cls.env["fleet.vehicle.model.brand"].create({"name": "Steps MAQ QA"})
        model = cls.env["fleet.vehicle.model"].create({"name": "Tractor QA", "brand_id": brand.id})
        cls.vehicle = cls.env["fleet.vehicle"].create({
            "model_id": model.id, "company_id": cls.company.id, "es_maquina": True,
        })
        cls.registry = cls.env["step.hrs.machinery"].create({"company_id": cls.company.id})

    def _line(self, **values):
        return self.env["step.hrs.machinery.line"].create(dict({
            "machinery_id": self.registry.id, "machinery_ids": self.vehicle.id, "hrs_maquina": 2,
            "step_maq_fuel_opening": 18, "step_maq_fuel_refill": 4, "step_maq_fuel_rate": 3,
        }, **values))

    def test_estimate_and_reported_consumption_use_one_tank(self):
        line = self._line(step_maq_fuel_source="estimate")
        self.assertEqual(line.step_maq_fuel_estimated, 6)
        self.assertEqual(line.step_maq_fuel_closing, 16)
        line.write({"step_maq_fuel_source": "closing", "step_maq_fuel_reading": 15})
        self.assertEqual(line.step_maq_fuel_adjustment, 1)
        self.assertEqual(line.step_maq_fuel_used, 7)
        line._apply_standard_cost()
        self.assertEqual(line.lrts_combustible, 7)
        line.write({"step_maq_fuel_source": "actual", "step_maq_fuel_reading": 0})
        self.assertEqual(line.step_maq_fuel_closing, 22)

    def test_rejects_invalid_balance_and_keeps_existing_capture(self):
        with self.assertRaises(ValidationError), self.cr.savepoint():
            self._line(step_maq_fuel_source="closing", step_maq_fuel_reading=23)
        self.company.step_maq_nursery_enabled = False
        with self.assertRaises(ValidationError), self.cr.savepoint():
            self._line(step_maq_fuel_source="actual", step_maq_fuel_reading=4)
        line = self._line(lrts_combustible=3)
        line._apply_standard_cost()
        self.assertEqual(line.lrts_combustible, 3)

    def test_native_form_contains_production_links_and_tank_fields(self):
        view = self.registry.get_view(view_type="form")["arch"]
        for field in ("step_maq_production_id", "step_maq_workorder_id", "step_maq_fuel_closing"):
            self.assertIn(f'name="{field}"', view)
