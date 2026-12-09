from datetime import date

from odoo import Command
from odoo.exceptions import AccessError
from odoo.tests import Form, TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestJobCompanyCost(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env["res.company"].create({"name": "T301 Budget Company", "currency_id": cls.env.ref("base.USD").id})
        cls.env = cls.env(context=dict(cls.env.context, allowed_company_ids=cls.company.ids))
        cls.job = cls.env["hr.job"].create({"name": "T301 Test Job", "company_id": cls.company.id})
        cls.calendar = cls.env["resource.calendar"].create({
            "name": "T301 Hours", "company_id": cls.company.id, "tz": "UTC",
            "attendance_ids": [Command.create({"name": str(day), "dayofweek": str(day),
                               "hour_from": 8, "hour_to": 16, "day_period": "morning"}) for day in range(5)],
        })
        cls.period = date(2030, 11, 1)

    def test_cargo_cost_form_reads_rates_and_calendar(self):
        if "previred.indicator" not in self.env or "rate_base" not in self.company._fields:
            self.skipTest("Monthly statutory data provider unavailable")
        self.company.write({"rate_base": 0.93, "rate_additional": 0.25})
        indicator = self.env["previred.indicator"]
        values = {"name": "T301 Rates", "date": self.period, "tasa_sis": 1.79,
                  "renta_protegida": 0.9, "expectativa_vida": 0.71, "plazo_fijo_empleador": 3,
                  "plazo_indefinido_empleador": 2.4, "plazo_indefinido_empleador_more_11": 0.8,
                  "tope_afiliados_afp": 3729590, "tope_seguro_cesantia": 5602673}
        if "source_url" in indicator._fields:
            values["source_url"] = "https://www.previred.com/indicadores-previsionales/"
        indicator.create(values)
        self.env["resource.calendar.leaves"].create({"name": "T301 Holiday", "calendar_id": self.calendar.id,
            "date_from": "2030-11-01 00:00:00", "date_to": "2030-11-02 00:00:00"})
        with Form(self.job, view="hr.view_hr_job_form") as form:
            form.step_cost_period = self.period
            form.step_cost_calendar_id = self.calendar
            form.step_cost_scheme = "project"
            form.step_cost_wage = 551000
            form.step_cost_gratuity = 142750
            form.step_cost_other_taxable = 20000
            form.step_cost_other_nontaxable = 50000
        self.assertFalse(self.job.step_cost_status)
        self.assertEqual(self.job.step_cost_currency_id, self.env.ref("base.CLP"))
        self.assertEqual(self.company.currency_id, self.env.ref("base.USD"))
        self.assertEqual((self.job.step_cost_workdays, self.job.step_cost_workhours), (20, 160))
        self.assertAlmostEqual(self.job.step_cost_employer_rate, 1.18)
        self.assertEqual(self.job.step_cost_sis, 12776)
        self.assertEqual(self.job.step_cost_insurance, 32904)
        self.assertEqual(self.job.step_cost_employer, 8422)
        self.assertEqual(self.job.step_cost_vacation, 33289)
        self.assertEqual(self.job.step_cost_ias, 59455)
        self.assertEqual(self.job.step_cost_monthly, 910596)
        self.assertAlmostEqual(self.job.step_cost_daily, 45529.8, places=2)
        self.assertAlmostEqual(self.job.step_cost_hourly, 5691.23, places=2)
        self.job.step_cost_scheme = "fixed"
        self.assertEqual(self.job.step_cost_ias, 0)
        self.assertEqual(self.job.step_cost_monthly, 851141)

    def test_period_without_rates_stays_pending(self):
        self.job.write({"step_cost_period": date(2031, 6, 1), "step_cost_scheme": "fixed", "step_cost_wage": 500000})
        self.assertTrue(self.job.step_cost_status)
        self.assertFalse(self.job.step_cost_monthly)

    def test_hr_user_cannot_read_budget_but_can_edit_job(self):
        groups = self.env.ref("hr.group_hr_user")
        recruiter = self.env.ref("hr_recruitment.group_hr_recruitment_user", raise_if_not_found=False)
        if recruiter:
            groups |= recruiter
        user = self.env["res.users"].create({"name": "T301 HR User", "login": "t301-hr-user",
            "company_id": self.company.id, "company_ids": [Command.set(self.company.ids)],
            "groups_id": [Command.set(groups.ids)]})
        job = self.job.with_user(user).with_context(allowed_company_ids=self.company.ids)
        job.write({"name": "Renamed T301 job", "company_id": self.company.id})
        with self.assertRaises(AccessError):
            job.read(["step_cost_wage"])
