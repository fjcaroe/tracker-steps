from odoo import Command
from odoo.exceptions import UserError
from odoo.tests import tagged
from odoo.tools.safe_eval import safe_eval
from lxml import etree
from odoo.addons.step_packing_fruit_proforma.tests.common import FruitProformaCase


@tagged('post_install', '-at_install')
class TestMonthlyPackingPrices(FruitProformaCase):
    def setUp(self):
        super().setUp()
        scope = {'company_id': self.root.id, 'company_ids': [Command.set((self.root | self.branch).ids)]}
        group = self.env['step.management.caliber.group'].create({'name': 'QA270', 'code': 'QA270', **scope})
        self.calibers = self.env['step.management.fruit.caliber'].create([
            {'name': 'QA270 '+code, 'code': code, 'group_id': group.id, **scope}
            for code in ('QA270-A', 'QA270-B')
        ])
        fruit_category = self.env['product.category'].create({'name': '1 Fruta'})
        self.excluded = self.env['product.product'].with_company(self.branch).create({
            'name': 'QA270 fruta excluida', 'categ_id': fruit_category.id,
            'weight': 10, 'is_storable': True, 'step_export_enabled': True,
            'step_export_base_product_id': self.base.product_tmpl_id.id,
        })
        self.first, self.first_tag, _ = self._case(kilos=20, tag_values={'fruit_caliber_id': self.calibers[0].id})
        self.second, self.second_tag, _ = self._case(
            kilos=30, output_product=self.excluded,
            tag_values={'fruit_caliber_id': self.calibers[1].id})
        (self.first_tag | self.second_tag).action_step_validate_tag()
        self.price_list = self._as_accountant(self.env['product.pricelist']).create({
            'name': 'QA270 precios USD por calibre', 'currency_id': self.env.ref('base.USD').id,
            'step_advance_price': True, 'step_advance_company_ids': [Command.set(self.branch.ids)],
            'date_init': '2026-11-01', 'date_end': '2026-11-30', 'especie_id': self.species.id,
            'item_ids': [Command.create(self._rule_values(99)),
                         Command.create(self._rule_values(1.5, self.calibers[0]))],
        })

    def _rule_values(self, price, caliber=None):
        return {'applied_on': '3_global', 'compute_price': 'fixed', 'fixed_price': price,
                'step_advance_caliber_id': caliber.id if caliber is not None else False}

    def _price_wizard(self):
        wizard = self._wizard()
        wizard.write({'step_monthly_pricing': 'pricelist', 'step_monthly_pricelist_id': self.price_list.id,
                      'step_monthly_price_date': '2026-12-03'})
        return wizard

    def test_monthly_prices_each_caliber_and_converts_reviewed_bill(self):
        self.price_list.item_ids = [Command.create(self._rule_values(2.25, self.calibers[1]))]
        wizard = self._price_wizard()
        counts = self._stock_counts()
        quote = self._prepare(self.first | self.second, wizard)
        self.assertEqual(quote.currency_id, self.branch.currency_id)
        self.assertEqual(quote.step_monthly_pricelist_id, self.price_list)
        self.assertEqual(quote.step_monthly_exchange_rate, 1)
        self.assertFalse(quote.step_fruit_contract_ids)
        self.assertFalse(quote.step_advance_proforma)
        self.assertEqual(quote.order_line.product_qty, 50)
        self.assertEqual(quote.order_line.product_uom, self.base.uom_id)
        self.assertAlmostEqual(quote.amount_untaxed, 97.5)
        rows = {row['caliber_id']: row for row in quote.order_line.step_fruit_source_rows}
        self.assertEqual([rows[c.id]['source_price'] for c in self.calibers], [1.5, 2.25])
        self.assertEqual([rows[c.id]['source_amount'] for c in self.calibers], [30, 67.5])
        self.assertEqual(self._prepare(self.first | self.second, wizard).ids, quote.ids)
        self._approve(quote)
        bill = self._convert(quote)
        self.assertAlmostEqual(bill.amount_untaxed, 97.5)
        self.assertEqual(self._stock_counts(), counts)

    def _use_chilean_pesos(self):
        (self.root | self.branch).write({'currency_id': self.env.ref('base.CLP').id})

    def test_monthly_peso_list_is_visible_and_keeps_pesos_through_draft_invoice(self):
        self._use_chilean_pesos()
        clp = self.env.ref('base.CLP')
        self.price_list.currency_id = clp
        self.price_list.item_ids.filtered(lambda rule: rule.step_advance_caliber_id == self.calibers[0]).fixed_price = 500
        self.price_list.item_ids = [Command.create(self._rule_values(600, self.calibers[1]))]
        action = self.env.ref('step_producer_advances.action_monthly_producer_pricelists')
        lists = self._as_accountant(self.env['product.pricelist'])
        self.assertIn(self.price_list, lists.search(safe_eval(action.domain)))
        wizard = self._price_wizard()
        arch = etree.fromstring(wizard.get_view(view_type='form')['arch'])
        node = arch.xpath("//field[@name='step_monthly_pricelist_id']")[0]
        domain = safe_eval(node.get('domain'), {'company_id': self.branch.id})
        self.assertIn(self.price_list, lists.search(domain))
        counts = self._stock_counts()
        quote = self._prepare(self.first | self.second, wizard)
        self.assertEqual(quote.currency_id, clp)
        self.assertEqual(quote.step_monthly_exchange_rate, 1)
        self.assertEqual(quote.amount_untaxed, 28000)
        rows = quote.order_line.step_fruit_source_rows
        self.assertEqual({row['source_currency_id'] for row in rows}, {clp.id})
        self.assertEqual(sum(row['amount'] for row in rows), 28000)
        self.assertEqual(self._prepare(self.first | self.second, wizard), quote)
        self._approve(quote)
        bill = self._convert(quote)
        self.assertEqual(bill.currency_id, clp)
        self.assertEqual(bill.amount_untaxed, 28000)
        self.assertEqual(self._stock_counts(), counts)

    def test_monthly_dollar_list_still_converts_once_into_company_pesos(self):
        self._use_chilean_pesos()
        clp, usd = self.env.ref('base.CLP'), self.env.ref('base.USD')
        for currency, rate in ((clp, 1), (usd, 1 / 900)):
            self.env['res.currency.rate'].create({'name': '2026-12-03', 'company_id': self.root.id,
                                                 'currency_id': currency.id, 'rate': rate})
        self.price_list.item_ids = [Command.create(self._rule_values(2.25, self.calibers[1]))]
        wizard = self._price_wizard()
        quote = self._prepare(self.first | self.second, wizard)
        self.assertEqual(quote.currency_id, clp)
        # Native currency conversion retains floating-point noise below the
        # displayed rate precision; the monetary assertions remain exact.
        self.assertAlmostEqual(quote.step_monthly_exchange_rate, 900, places=8)
        self.assertEqual(quote.amount_untaxed, 87750)
        self.assertEqual({row['source_currency_id'] for row in quote.order_line.step_fruit_source_rows}, {usd.id})
        self._approve(quote)
        bill = self._convert(quote)
        self.assertEqual(bill.currency_id, clp)
        self.assertEqual(bill.amount_untaxed, 87750)

    def test_monthly_other_currency_does_not_bypass_supported_currency_check(self):
        self.price_list.currency_id = self.env.ref('base.EUR')
        wizard = self._price_wizard()
        with self.assertRaisesRegex(UserError, 'CLP o USD'):
            wizard.action_prepare_bills()
        self.assertFalse((self.first_tag | self.second_tag).step_fruit_proforma_id)

    def test_monthly_rejects_missing_caliber_without_generic_fallback(self):
        wizard = self._price_wizard()
        with self.assertRaisesRegex(UserError, 'QA270-B'):
            wizard.action_prepare_bills()
        self.assertFalse((self.first_tag | self.second_tag).step_fruit_proforma_id)

    def test_monthly_excludes_unpriced_fruit_before_pricing_and_keeps_other_sources(self):
        wizard = self._price_wizard()
        wizard.step_monthly_excluded_product_ids = self.excluded
        quote = self._prepare(self.first, wizard)
        self.assertEqual(quote.step_fruit_tag_ids, self.first_tag)
        self.assertEqual(quote.step_fruit_production_ids, self.first)
        self.assertFalse(self.second_tag.step_fruit_proforma_id)
        self.assertEqual(quote.order_line.product_qty, 20)
        self.assertEqual(self._prepare(self.first, wizard).id, quote.id)
        self._approve(quote)
        self.assertEqual(self._convert(quote).amount_untaxed, 30)

    def test_contract_monthly_excludes_fruit_and_validates_category(self):
        wizard = self._wizard()
        other = self.env['product.product'].create({'name': 'QA270 insumo'})
        wizard.step_monthly_excluded_product_ids = other
        with self.assertRaisesRegex(UserError, 'categoría de fruta'):
            wizard.action_prepare_bills()
        wizard.step_monthly_excluded_product_ids = self.excluded
        quote = self._prepare(self.first, wizard)
        self.assertEqual(quote.step_fruit_tag_ids, self.first_tag)
        self.assertFalse(self.second_tag.step_fruit_proforma_id)
