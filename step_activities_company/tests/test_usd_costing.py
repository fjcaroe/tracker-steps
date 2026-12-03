from datetime import date

from odoo import Command
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestActivityUSDCosting(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.usd = cls.env.ref('base.USD')
        cls.company = cls.env['res.company'].create({
            'name': 'QA Activities USD', 'currency_id': cls.env.ref('base.CLP').id,
            'sema_corrida_legal': False, 'gratificacion_legal': False,
            'step_seguro': 0.0, 'step_feriado': 0.0, 'step_ias': 0.0,
        })
        cls.day = date(2099, 11, 25)
        cls.tarjas = cls.env['step.tarja'].with_company(cls.company)
        cls.rates = cls.env['res.currency.rate']
        cls.partner = cls.env['res.partner'].create({'name': 'QA Activities USD contractor'})

    def _activity(self, kind, **extra):
        crew = self.env['hr.salary.custom'].with_company(self.company).create({
            'name': 'QA Activities USD crew', 'group_type': kind, 'partner_id': self.partner.id,
        })
        crew_field = 'salary_id' if kind == 'propio' else 'salary_id_contrac'
        return self.tarjas.create({
            'tarja_type': kind, 'date': self.day, crew_field: crew.id,
            'partner_id': self.partner.id, **extra,
        })

    def _rate(self, day, rate, company):
        return self.rates.create({
            'currency_id': self.usd.id, 'name': day, 'company_id': company.id, 'rate': rate,
        })

    def test_activity_usd_costs_use_native_own_and_contractor_amounts(self):
        self._rate(self.day, 0.001, self.company)
        own = self._activity('propio', tarja_line=[Command.create({'quantity': 2, 'tarifa': 30000})])
        contractor = self._activity('contratista', tarja_cost_line=[
            Command.create({'quantity': 2, 'tarifa': 30000}),
            Command.create({'quantity': 1, 'tarifa': 35000}),
        ])
        activities = own | contractor
        activities.action_auto()
        activities.action_costeo()
        self.assertEqual(activities.mapped('state'), ['costo', 'costo'])
        self.assertEqual(own.tarja_line.cost_empresa, 60000)
        self.assertEqual(activities.mapped('activity_cost_base'), [60000, 95000])
        self.assertEqual(activities.mapped('activity_cost_usd'), [60, 95])
        self.assertEqual(activities.mapped('activity_usd_rate_date'), [self.day, self.day])
        self.assertEqual(activities.mapped('activity_usd_rate'), [1000, 1000])
        self.assertFalse(activities.invoice_id)

    def test_activity_usd_quote_excludes_foreign_future_and_stale_rates(self):
        other = self.env['res.company'].create({'name': 'QA Unrelated USD company'})
        self._rate(self.day, 0.002, other)
        self._rate(date(2099, 11, 26), 0.004, self.company)
        self._rate(date(2099, 11, 18), 0.008, self.company)
        activity = self._activity('contratista', tarja_cost_line=[
            Command.create({'quantity': 1, 'tarifa': 30000}),
        ])
        self.assertFalse(activity.activity_usd_rate_date)
        self.assertEqual(activity.activity_cost_usd, 0)
        self.assertEqual(activity.activity_cost_base, 30000)
        self._rate(date(2099, 11, 24), 0.001, self.company)
        self.env.invalidate_all()
        self.assertEqual(activity.activity_usd_rate_date, date(2099, 11, 24))
        self.assertEqual(activity.activity_cost_usd, 30)
