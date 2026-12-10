from odoo import Command
from odoo.exceptions import ValidationError
from odoo.tests import Form, TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestMiningMachinery(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.company.step_mining_company = True
        cls.project = cls.env["project.project"].create({
            "name": "T310", "company_id": cls.company.id, "mining_project": True,
        })
        cls.truck_category = cls.env["fleet.vehicle.model.category"].create({
            "name": "T310 Truck", "step_mining_vehicle_kind": "truck",
        })
        cls.machine_category = cls.env["fleet.vehicle.model.category"].create({
            "name": "T310 Machine", "step_mining_vehicle_kind": "machine",
        })
        brand = cls.env["fleet.vehicle.model.brand"].create({"name": "T310"})
        fuel = cls.env["product.template"].create({"name": "T310 Fuel", "standard_price": 2000})
        cls.truck = cls.env["fleet.vehicle"].create({
            "model_id": cls.env["fleet.vehicle.model"].create({
                "name": "T310 Truck", "brand_id": brand.id, "category_id": cls.truck_category.id,
            }).id, "company_id": cls.company.id, "odometer_unit": "kilometers",
            "step_product_id": fuel.id, "category_id": cls.truck_category.id,
        })
        cls.machine = cls.env["fleet.vehicle"].create({
            "model_id": cls.env["fleet.vehicle.model"].create({
                "name": "T310 Machine", "brand_id": brand.id, "category_id": cls.machine_category.id,
            }).id, "company_id": cls.company.id, "category_id": cls.machine_category.id,
        })
        cls.driver = cls.env["hr.employee"].create({
            "name": "T310 Driver", "company_id": cls.company.id, "step_mining_driver": True,
        })
        cls.operator = cls.env["hr.employee"].create({
            "name": "T310 Operator", "company_id": cls.company.id, "step_mining_operator": True,
        })
        cls.task = cls.env["product.product"].create({
            "name": "T310 Haul", "is_labor": True, "grupo_labor": "manten", "step_mining_task": True,
        })
        cls.product = cls.env["product.product"].create({"name": "T310 Tailings"})
        cls.register = cls.env["step.hrs.machinery"].with_context(default_step_mining_work=True)
        cls.view = cls.env.ref("step_mining_machinery.view_mining_machinery_form")

    def test_truck_records_kilometers_and_costs_hours_from_project_form(self):
        usd = self.env.ref("base.USD")
        if self.company.currency_id != usd:
            rate = self.env["res.currency.rate"]
            rate.create({"currency_id": usd.id, "company_id": self.company.id, "name": "2001-01-10", "rate": 0.001})
            rate.create({"currency_id": usd.id, "company_id": self.company.id, "name": "2001-01-11", "rate": 0.002})
        form = Form(self.register, view=self.view)
        form.date = "2001-01-10"
        form.step_mining_project_id = self.project
        with form.hrs_machinery_line.new() as line:
            line.step_mining_category_id = self.truck_category
            line.machinery_ids = self.truck
            line.employee_id = self.driver
            line.step_mining_task_id = self.task
            line.odometer_init = 100
            line.odometer_end = 180
            line.hrs_maquina = 4
            line.lrts_combustible = 8
            line.step_mining_product_id = self.product
            line.step_mining_quantity = 20
        record = form.save()
        record.action_progress()
        record.action_listo()
        record.action_cost()
        line = record.hrs_machinery_line
        self.assertEqual(record.state, "costed")
        self.assertEqual(line.hrs_maquina, 4)
        self.assertEqual(line.step_mining_kilometers, 80)
        self.assertEqual(line.step_mining_uom_id, self.product.uom_id)
        self.assertEqual(line.step_mining_quantity, 20)
        self.assertEqual(line.step_mining_usd_id, usd)
        self.assertEqual(line.total_machine_cost, 16000)
        self.assertEqual(line.step_mining_cost_usd, 16000 if self.company.currency_id == usd else 16)
        self.assertEqual(line.step_mining_fuel_usd, line.step_mining_cost_usd)
        self.assertFalse(self.truck.driver_id)
        self.assertTrue(self.env["fleet.vehicle.odometer"].search_count([
            ("vehicle_id", "=", self.truck.id), ("value", "=", 180),
        ]))

    def test_driver_cannot_be_assigned_to_a_machine(self):
        with self.assertRaisesRegex(ValidationError, "empleado habilitado"), self.cr.savepoint():
            self.register.create({
                "step_mining_project_id": self.project.id,
                "hrs_machinery_line": [Command.create({
                    "step_mining_category_id": self.machine_category.id, "machinery_ids": self.machine.id,
                    "employee_id": self.driver.id, "step_mining_task_id": self.task.id, "hrs_maquina": 2,
                })],
            })

    def test_agricultural_record_still_starts_without_project(self):
        record = self.register.with_context(default_step_mining_work=False).create({})
        self.assertFalse(record.step_mining_project_id)
        self.assertFalse(record.step_mining_work)
