from datetime import date
from decimal import Decimal
from unittest.mock import Mock, patch

from odoo.tests import TransactionCase, tagged

from ..publication import MONTHS, observation, parse, select_year, table_url


@tagged('post_install', '-at_install', 'step_account_bcch_rates')
class TestBankRates(TransactionCase):
    def test_bank_tables_bind_year_and_keep_blank_days(self):
        headings = ''.join('<th>%s</th>' % name for name in ('Día', *MONTHS))
        values = ''.join('<td></td>' for _month in MONTHS[:-1])
        template = ('<select><option selected>{year}</option></select><table id="gr">'
                    '<tr>{headings}</tr><tr><th>1</th>{values}<td>{value}</td></tr></table>')
        source = template.format(year=2026, headings=headings, values=values, value='1.034,97')
        table = parse(source.encode())
        day = date(2026, 12, 1)
        self.assertEqual(observation(table, 'USD', day), (day, Decimal('1034.97')))
        self.assertIsNone(observation(table, 'USD', date(2026, 11, 1)))
        with self.assertRaisesRegex(ValueError, 'año solicitado'):
            observation(table, 'USD', date(2025, 12, 1))
        with self.assertRaisesRegex(ValueError, 'Importe inválido'):
            observation(parse(source.replace('1.034,97', '1,034.97').encode()), 'USD', day)
        index = parse(b'<a href="https://example.org/indicadoressiete/secure/Serie.aspx?gcode=PRE_TCO">USD</a>')
        with self.assertRaisesRegex(ValueError, 'serie única'):
            table_url(index, 'PRE_TCO')

    def test_year_selector_posts_requested_period_and_preserves_validation(self):
        html = (
            '<form><input type="hidden" name="__VIEWSTATE" value="state">'
            '<select name="DrDwnFechas"><option value="2026">2026</option>'
            '<option value="2027" selected>2027</option></select></form>'
        )
        initial = parse(html.encode())
        selected = parse(html.replace('value="2026"', 'value="2026" selected')
                         .replace('value="2027" selected', 'value="2027"').encode())
        post = Mock(return_value=selected)
        self.assertIs(select_year(initial, 2026, post), selected)
        post.assert_called_once_with({
            '__VIEWSTATE': 'state', '__EVENTTARGET': 'DrDwnFechas',
            '__EVENTARGUMENT': '', 'DrDwnFechas': '2026',
        })
        post.reset_mock()
        self.assertIs(select_year(selected, 2026, post), selected)
        post.assert_not_called()
        with self.assertRaisesRegex(ValueError, 'no ofrece el año'):
            select_year(initial, 2025, post)

    def test_standard_update_uses_observation_dates_and_preserves_saved_rates(self):
        clp = self.env.ref('base.CLP')
        usd = self.env.ref('base.USD')
        usd.active = True
        company = self.env['res.company'].create({
            'name': 'QA259 Banco Central', 'currency_id': clp.id, 'currency_provider': 'mindicador',
        })
        branch = self.env['res.company'].create({
            'name': 'QA259 Sucursal', 'parent_id': company.id, 'currency_provider': 'mindicador',
        })
        day = date(2026, 12, 1)
        older = date(2026, 11, 30)
        rates = self.env['res.currency.rate']
        previous = rates.create({'company_id': company.id, 'currency_id': usd.id, 'name': older, 'rate': 0.002})
        company = company.with_company(company)
        with patch('odoo.addons.step_account_bcch_rates.company.fields.Date.context_today', return_value=day), \
             patch('odoo.addons.step_account_bcch_rates.company.cached_rates', return_value={
                 'USD': (day, Decimal('1034.97')),
             }), patch('odoo.addons.step_account_bcch_rates.company.published_rates', return_value={
                 'USD': (day, Decimal('1034.97')),
             }):
            self.assertTrue(company.update_currency_rates())
            current = rates.search([('company_id', '=', company.id), ('currency_id', '=', usd.id), ('name', '=', day)])
            self.assertEqual(len(current), 1)
            self.assertAlmostEqual(current.rate, 1 / 1034.97, places=10)
            current.rate = 0.0011
            self.assertTrue(branch.with_company(branch).update_currency_rates())
            self.assertEqual(current.rate, 0.0011)
            self.assertEqual(previous.rate, 0.002)
            self.assertFalse(rates.search_count([('company_id', '=', branch.id), ('currency_id', '=', usd.id)]))
