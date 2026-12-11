from odoo import Command
from odoo.exceptions import UserError
from odoo.tests import tagged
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
        self.excluded = self.finished.copy({
            'name': 'QA270 fruta excluida', 'categ_id': fruit_category.id,
            'step_export_base_product_id': self.base.product_tmpl_id.id,
        })
        self.first, self.first_tag, _ = self._case(kilos=20, tag_values={'fruit_caliber_id': self.calibers[0].id})
        self.second, self.second_tag, _ = self._case(kilos=30, tag_values={
            'fruit_caliber_id': self.calibers[1].id,
            'step_tag_line_ids': [Command.clear(), Command.create({
                'producer_id': self.producer.id, 'product_id': self.excluded.id,
                'quantity': 3, 'boxes': 3, 'kilos': 30,
            })],
        })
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
