from odoo.exceptions import AccessError
from odoo.tests import Form, TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestMachineryCategoryCost(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.other_company = cls.env["res.company"].create({"name": "Category Cost Other Company"})
        cls.category = cls.env["fleet.vehicle.model.category"].create({"name": "Category Cost Test"})
        cls.service = cls.env["type.service.machinery"].create({"name": "Category Cost Test", "company_id": False})

    def test_cost_form_saves_and_calculates(self):
        view = "fleet.fleet_vehicle_model_category_view_form"
        with Form(self.category, view=view) as category:
            category.step_fuel_liters_per_hour = 1.5
            category.step_fuel_unit_cost = 10
            category.step_standard_monthly_hours = 100
            with category.step_monthly_consumption_ids.new() as line:
                line.service_id = self.service
                line.monthly_amount = 5000
            with category.step_monthly_provision_ids.new() as line:
                line.service_id = self.service
                line.hourly_amount = 20
        self.assertEqual(self.category.step_fuel_hour_cost, 15)
        self.assertEqual(self.category.step_consumption_hour_cost, 50)
        self.assertEqual(self.category.step_provision_hour_cost, 20)
        self.assertEqual(self.category.step_standard_hour_cost, 85)
        self.category.step_monthly_consumption_ids.hourly_amount = 40
        self.assertEqual(self.category.step_standard_hour_cost, 75)
        self.category.step_standard_monthly_hours = 0
        self.category.step_monthly_consumption_ids.hourly_amount = 0
        self.assertEqual(self.category.step_standard_hour_cost, 35)

    def test_vehicle_cost_uses_kilometers_and_preserves_hourly_cost(self):
        if "step_mining_vehicle_kind" not in self.category._fields:
            self.skipTest("Mining vehicle classification is not installed.")
        self.category.step_mining_vehicle_kind = "truck"
        self.assertTrue(self.category.step_cost_by_kilometer)
        with Form(self.category, view="fleet.fleet_vehicle_model_category_view_form") as form:
            form.step_fuel_kilometers_per_liter = 5
            form.step_fuel_unit_cost = 1000
            form.step_standard_monthly_kilometers = 2000
            with form.step_monthly_consumption_ids.new() as line:
                line.service_id = self.service
                line.monthly_amount = 60000
            with form.step_monthly_provision_ids.new() as line:
                line.service_id = self.service
                line.monthly_amount = 20000
        self.assertEqual(self.category.step_fuel_kilometer_cost, 200)
        self.assertEqual(self.category.step_monthly_consumption_ids.kilometer_amount, 30)
        self.assertEqual(self.category.step_monthly_provision_ids.kilometer_amount, 10)
        self.assertEqual(self.category.step_standard_kilometer_cost, 240)
        self.category.step_mining_vehicle_kind = "pickup"
        self.assertTrue(self.category.step_cost_by_kilometer)
        self.category.step_standard_monthly_kilometers = 4000
        self.assertEqual(self.category.step_standard_kilometer_cost, 220)
        self.assertEqual(self.category.with_company(self.other_company).step_standard_kilometer_cost, 0)
        self.category.step_standard_monthly_kilometers = 0
        self.assertEqual(self.category.step_standard_kilometer_cost, 200)
        self.category.step_mining_vehicle_kind = "machine"
        self.assertFalse(self.category.step_cost_by_kilometer)
        self.category.step_standard_monthly_hours = 100
        self.assertEqual(self.category.step_standard_hour_cost, 800)

    def test_each_company_reads_its_own_costs(self):
        line = self.env["step.machinery.category.cost.line"]
        for company, hours, monthly in ((self.company, 100, 1000), (self.other_company, 80, 1600)):
            category = self.category.with_company(company)
            category.step_standard_monthly_hours = hours
            line.with_company(company).create({"category_id": category.id, "service_id": self.service.id,
                                               "kind": "consumption", "monthly_amount": monthly})
        self.assertEqual(self.category.step_standard_hour_cost, 10)
        other = self.category.with_company(self.other_company)
        self.assertEqual(other.step_standard_hour_cost, 20)
        self.assertEqual(self.category.step_monthly_consumption_ids.company_id, self.company)
        self.assertEqual(other.step_monthly_consumption_ids.company_id, self.other_company)

    def test_fleet_user_can_read_without_editing_cost_lines(self):
        user = self.env["res.users"].create({
            "name": "Category Cost Reader", "login": "category-cost-reader",
            "company_id": self.company.id, "company_ids": [(6, 0, self.company.ids)],
            "groups_id": [(6, 0, self.env.ref("fleet.fleet_group_user").ids)],
        })
        model = self.env["step.machinery.category.cost.line"]
        line = model.create({"category_id": self.category.id, "service_id": self.service.id,
                             "kind": "provision", "hourly_amount": 50})
        model.with_company(self.other_company).create({"category_id": self.category.id,
            "service_id": self.service.id, "kind": "provision", "hourly_amount": 80})
        scoped = model.with_user(user).with_context(allowed_company_ids=self.company.ids)
        self.assertEqual(scoped.search([("category_id", "=", self.category.id)]).ids, line.ids)
        with self.assertRaises(AccessError):
            line.with_user(user).with_context(allowed_company_ids=self.company.ids).write({"hourly_amount": 7})
