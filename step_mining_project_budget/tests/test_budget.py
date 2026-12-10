from freezegun import freeze_time

from odoo import Command
from odoo.exceptions import ValidationError
from odoo.tests import Form, TransactionCase, tagged


@tagged("post_install", "-at_install")
@freeze_time("2026-12-10 12:00:00")
class TestMiningBudget(TransactionCase):

    def setUp(self):
        super().setUp()
        self.clp = self.env.ref("base.CLP")
        self.usd = self.env.ref("base.USD")
        self.company = self.env["res.company"].create({"name": "T302 CLP", "currency_id": self.clp.id})
        self.project = self.env["project.project"].create({
            "name": "T302 Relave", "mining_project": True, "company_id": self.company.id,
            "date_start": "2026-12-01", "date": "2026-12-31", "mining_budget_date": "2026-12-01",
        })
        self.task = self.env["project.task"].create({"name": "Transporte", "project_id": self.project.id})
        self.product = self.env["product.product"].with_company(self.company).create({
            "name": "T302 Combustible", "standard_price": 1000, "company_id": self.company.id,
        })
        self.category = self.env["fleet.vehicle.model.category"].create({"name": "T302 Tolva"})
        self.rate = self.env["step.management.exchange.rate"].create({
            "company_id": self.company.id, "currency_id": self.usd.id, "year": 2026,
            "month": "12", "company_value_per_unit": 1000,
        })

    def test_native_task_form_calculates_cost_and_converts(self):
        with Form(self.task) as form:
            with form.mining_budget_line_ids.new() as line:
                line.kind = "truck"
                line.category_id = self.category
                line.product_id = self.product
                line.date_start = "2026-12-01"
                line.date_end = "2026-12-02"
                line.unit = "km"
                line.count = 3
                line.shifts = 2
                line.trips = 5
                line.distance = 15
                line.usage = 0.5
        line = self.task.mining_budget_line_ids
        self.project.mining_rate_id = self.rate
        self.assertEqual(line.operation_quantity, 900)
        self.assertEqual(line.quantity, 450)
        self.assertEqual(line.unit_cost, 1000)
        self.assertEqual(self.project.mining_days, 31)
        self.assertEqual(self.project.mining_total_clp, 450000)
        self.assertEqual(self.project.mining_total_usd, 450)
        self.product.with_company(self.company).standard_price = 1100
        self.assertEqual(self.project.mining_total_clp, 495000)

    def test_usd_company_inverse_budget_quote(self):
        self.company.currency_id = self.usd
        rate = self.env["step.management.exchange.rate"].create({
            "company_id": self.company.id, "currency_id": self.clp.id, "year": 2026,
            "month": "12", "company_value_per_unit": 0.001,
        })
        self.project.mining_rate_id = rate
        self.task.mining_budget_line_ids = [Command.create({
            "kind": "expense", "product_id": self.product.id,
            "date_start": "2026-12-03", "date_end": "2026-12-03", "count": 2,
        })]
        self.assertEqual(self.project.mining_quote, 1000)
        self.assertEqual(self.project.mining_total_clp, 2000000)
        self.assertEqual(self.project.mining_total_usd, 2000)

    def test_rejects_line_outside_project(self):
        with self.assertRaises(ValidationError), self.cr.savepoint():
            self.task.mining_budget_line_ids = [Command.create({
                "kind": "expense", "product_id": self.product.id,
                "date_start": "2027-01-01", "date_end": "2027-01-01", "count": 1,
            })]

    def test_budget_date_allows_retroactive_lines_and_protects_existing_dates(self):
        with Form(self.project) as form:
            form.mining_budget_date = "2026-12-03"
        entered = self.project.create_date
        with self.assertRaisesRegex(ValidationError, "antes de la fecha del presupuesto"), self.cr.savepoint():
            self.task.mining_budget_line_ids = [Command.create({
                "kind": "expense", "product_id": self.product.id,
                "date_start": "2026-12-02", "date_end": "2026-12-03",
            })]
        self.task.mining_budget_line_ids = [Command.create({
            "kind": "expense", "product_id": self.product.id,
            "date_start": "2026-12-03", "date_end": "2026-12-04",
        })]
        with self.assertRaisesRegex(ValidationError, "antes de la fecha del presupuesto"), self.cr.savepoint():
            self.project.mining_budget_date = "2026-12-04"
        with self.assertRaisesRegex(ValidationError, "hoy o anterior"), self.cr.savepoint():
            self.project.mining_budget_date = "2026-12-11"
        self.assertEqual(str(self.project.mining_budget_date), "2026-12-03")
        self.assertEqual(self.project.create_date, entered)
