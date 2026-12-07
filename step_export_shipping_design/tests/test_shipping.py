from lxml import etree
from psycopg2 import IntegrityError
from odoo import Command
from odoo.exceptions import UserError, ValidationError, AccessError
from odoo.tests.common import TransactionCase, tagged, new_test_user
from odoo.tools import mute_logger


@tagged('post_install', '-at_install')
class ShippingCase(TransactionCase):
    def test_fixed_print_for_legacy_without_changing_tracking(self):
        shipment,_=self.sample()
        tracked=shipment.documentation_ids.filtered(lambda d:d.kind=='dus')
        tracked.write({'originals':9,'status':'received','instructions':'Operational note only'})
        reports=shipment.env['ir.actions.report']
        html,_=reports._render_qweb_html('step_export_shipping_design.instruction',shipment.ids)
        tree=etree.HTML(html)
        documentation=tree.xpath('//div[@data-section="documentation"]')[0]
        self.assertNotIn('Estado',''.join(documentation.itertext()))
        self.assertNotIn('Operational note only',''.join(documentation.itertext()))
        self.assertEqual(len(documentation.xpath('.//tbody/tr')),5)
        self.assertEqual(tracked.originals,9);self.assertEqual(tracked.status,'received')
        shipment.documentation_ids.unlink();shipment.freight_ids.unlink()
        html,_=reports._render_qweb_html('step_export_shipping_design.instruction',shipment.ids)
        tree=etree.HTML(html)
        self.assertEqual(len(tree.xpath('//div[@data-section="documentation"]//tbody/tr')),5)
        self.assertEqual(len(tree.xpath('//div[@data-section="freights"]//tbody/tr')),13)
        self.assertFalse(shipment.documentation_ids);self.assertFalse(shipment.freight_ids)

    def test_freight_list_copy_and_completion_preserve_payment(self):
        shipment,_=self.sample(shared=False)
        thc=shipment.freight_ids.filtered(lambda f:f.concept_id.name=='THC')
        thc.payment='prepaid'
        original=shipment.freight_ids.ids
        shipment.action_complete_instruction_freights();shipment.action_complete_instruction_freights()
        self.assertEqual(shipment.freight_ids.ids,original)
        self.assertEqual(thc.payment,'prepaid')
        copied=shipment.copy({'shipment_number':'QA83/0002'})
        self.assertEqual(len(copied.freight_ids),len(original))
        self.assertEqual(copied.freight_ids.filtered(lambda f:f.concept_id==thc.concept_id).payment,'prepaid')
        self.assertEqual(dict(thc._fields['payment']._description_selection(thc.env)),{'collect':'Collect','prepaid':'Prepaid'})

    def test_product_blocks_and_critical_fields(self):
        shipment,_=self.sample()
        shipment.line_ids.copy({'shipment_id':shipment.id,'label':'Second cargo brand'})
        html,_=shipment.env['ir.actions.report']._render_qweb_html('step_export_shipping_design.instruction',shipment.ids)
        tree=etree.HTML(html)
        products=tree.xpath('//div[@data-section="product"]')
        self.assertEqual(len(products),2)
        self.assertTrue(all(len(block.xpath('.//tr'))==6 for block in products))
        for label in ('CANTIDAD CONTENEDORES','BOOKING','PUERTO DE EMBARQUE','TEMPERATURA °C'):
            self.assertTrue(tree.xpath('//th[@class="critical" and text()="%s"]'%label))
        self.assertIn('Second cargo brand',html.decode())

    def sample(self, shared=True):
        company = self.env['res.company'].create({'name':'QA Shipping Company','currency_id':self.env.ref('base.USD').id,
            'export_folio_mode':'shared' if shared else 'document','export_folio_initial':257, 'step_export_sale_format':True})
        env = self.env(context=dict(self.env.context,allowed_company_ids=company.ids,tracking_disable=True,mail_create_nosubscribe=True,no_reset_password=True))
        plans = env['account.analytic.plan'].with_context(lang='en_US')
        if shared and not plans.search_count([('name', '=', 'Embarque')]):
            plans.create({'name': 'Embarque'})
        receiver = env['res.partner'].create({'name':'QA Shipping Receiver','step_export_receiver':True})
        season = env['step.temporada'].create({'name':'QA Shipping Season'})
        species = env['step.especie'].create({'name':'QA Shipping Species','type_especie':'frutal','group_especie':'baya'})
        group = env['step.grupo.variedad'].create({'name':'QA Shipping Varieties','especie_id':species.id})
        variety = env['step.variedad'].create({'name':'QA Shipping Variety','cod_variedad':'QA81',
            'especie_id':species.id,'grupo_variedad_id':group.id})
        quality = env['step.management.fruit.quality'].create({'name':'QA Shipping Quality','code':'Q81','company_id':company.id})
        product = env['product.product'].create({'name':'QA Shipping Product','is_fruta':True})
        package = env['stock.package.type'].create({'name':'QA Shipping Pallet'})
        program = env['step.export.sales.program'].create({'name':'QA Shipping Program','partner_id':receiver.id,'season_id':season.id,
            'species_id':species.id,'product_id':product.id,'package_type_id':package.id,'date_start':'2026-11-02','date_end':'2026-11-16',
            'currency_id':company.currency_id.id,'rate_to_usd':1,'pallets_per_container':20,'boxes_per_pallet':480,'kg_per_box':1.5,
            'line_ids':[Command.create({'week_start':'2026-11-02','container_qty':1,'price_per_kg':1})]})
        program.action_validate(); program.action_activate()
        order = env['sale.order'].create({'partner_id':receiver.id,'company_id':company.id,'step_export_sale':True,
            'export_folio':257 if shared else 0, 'order_line':[Command.create({'product_id':product.id,'product_uom_qty':9600,'price_unit':1,
                'step_export_kg':14400,'step_export_boxes':9600})]})
        concept = env['step.export.exterior.expense.concept'].create({'name':'QA Shipping Freight','company_id':company.id})
        vals = {'name':'QA Shipping Instruction','company_id':company.id,'sales_program_id':program.id,'season_id':season.id,
            'species_id':species.id,'receiver_id':receiver.id,'booking':'QA BOOKING 81','freight_payment':'collect','temperature':-0.5,
            'ventilation':'15 CBM','thermograph_qty':2,'container_qty':1,'gross_kg':14500,'user_id':env.user.id,
            'departure_date':'2026-11-13','arrival_date':'2026-12-08','notes':'<p>QA Shipping observations</p>',
            'line_ids':[Command.create({'product_id':product.id,'variety_id':variety.id,'quality_id':quality.id,'label':'QA Brand',
                'pallet_qty':20,'boxes_per_pallet':480,'kg_per_box':1.5})],
            'freight_ids':[Command.create({'concept_id':concept.id,'payment':'collect'})]}
        if shared: vals['folio_sale_order_id']=order.id
        else: vals['shipment_number']='QA81/0001'
        shipment = env['step.export.export'].create(vals)
        order.step_export_shipment_id=shipment
        return shipment,order

    def test_shared_commercial_workflow_and_print(self):
        shipment,order=self.sample()
        self.assertEqual(order.name,'257');self.assertEqual(shipment.shipment_number,'257')
        self.assertEqual(shipment.commercial_folio,'257');self.assertEqual(order.export_document_number,'257')
        self.assertEqual(order.export_analytic_account_id, shipment.provision_analytic_account_id)
        self.assertEqual(order.export_analytic_account_id.name, '257')
        base_kinds = {'dus', 'bl', 'phyto', 'origin', 'bill'}
        instruction_docs = shipment.documentation_ids.filtered(lambda document: document.kind in base_kinds)
        self.assertCountEqual(instruction_docs.mapped('kind'), base_kinds)
        instruction_docs.filtered(lambda document: document.kind == 'dus').write({
            'originals': 5, 'status': 'sent', 'date': '2026-11-13',
        })
        self.assertEqual(shipment.box_qty,9600);self.assertEqual(shipment.kg_qty,14400)
        shipment.action_validate_shipment();self.assertEqual(shipment.state,'validated')
        values=order._prepare_invoice()
        self.assertEqual(values['export_folio_sale_order_id'],order.id)
        journal=shipment.env['account.journal'].create({'name':'QA Shipping Sales','code':'Q81','type':'sale','company_id':shipment.company_id.id})
        values['journal_id']=journal.id
        invoice=shipment.env['account.move'].create(values)
        self.assertEqual(invoice.export_document_number,'257')
        self.assertEqual(invoice.state,'draft')
        self.assertIn(invoice.name,(False,'/'))
        line = order.order_line
        if 'step_document_kg_per_box' in line._fields:
            line.product_packaging_id = order.env['product.packaging'].create({
                'name': 'QA Export Box', 'product_id': line.product_id.id,
                'qty': 1, 'step_packaging_group': 'export', 'step_export_kg_per_box': 1.5,
            })
        for report in ('step_sale_export_report.sale_note','step_sale_export_report.proforma'):
            commercial,_=shipment.env['ir.actions.report']._render_qweb_html(report,order.ids)
            self.assertIn('257',commercial.decode())
        html,_=shipment.env['ir.actions.report']._render_qweb_html('step_export_shipping_design.instruction',shipment.ids)
        for text in ('QA BOOKING 81','QA Brand','QA Shipping Quality','DOCUMENTACIÓN REQUERIDA','REF'):
            self.assertIn(text,html.decode())

    def test_independent_numbering_and_ordinary_orders(self):
        shipment,order=self.sample(shared=False)
        self.assertEqual(shipment.shipment_number,'QA81/0001');self.assertFalse(order.export_folio)
        self.assertEqual(order.export_document_number,order.name)
        second=order.copy();self.assertFalse(second.export_folio)
        self.assertEqual(order.company_id.export_folio_mode,'document')
        self.assertFalse(order.export_analytic_account_id)

    def test_export_analytics_confirm_and_post(self):
        shipment, order = self.sample()
        env = order.env
        company = order.company_id
        shipment_plan = order.export_analytic_account_id.root_plan_id

        def account(name):
            plan = env['account.analytic.plan'].create({'name': name})
            return env['account.analytic.account'].create({
                'name': name, 'plan_id': plan.id, 'company_id': company.id,
            })

        season_account = account('QA Season')
        species_account = account('QA Cost Center')
        other_account = account('QA Other Plan')
        wrong_shipment = env['account.analytic.account'].create({
            'name': 'QA Wrong Folio', 'plan_id': shipment_plan.id, 'company_id': company.id,
        })
        season = shipment.season_id
        season.write({'start_date': '2026-11-02', 'end_date': '2026-11-02', 'cost_id': season_account.id})
        shipment.species_id.cost_id = species_account
        self._prepare_export_analytics_sale(order, shipment.species_id)
        order.date_order = '2026-11-02 16:00:00'
        order.order_line.analytic_distribution = {f'{wrong_shipment.id},{other_account.id}': 100}

        seller = new_test_user(env, login='qa-t295-export-sales', groups='sales_team.group_sale_salesman',
                               company_id=company.id, company_ids=[Command.set(company.ids)])
        order.user_id = seller
        order.with_user(seller).action_confirm()
        self.assertEqual(order.state, 'sale')
        self.assertEqual(order.export_analytic_season_id, season)
        managed = (season_account | species_account | order.export_analytic_account_id).ids
        expected = {','.join(str(account_id) for account_id in sorted(managed)): 100, str(other_account.id): 100}
        self.assertEqual(order.order_line.analytic_distribution, expected)

        income = env['account.account'].create({
            'name': 'QA Sales', 'code': 'Q29501', 'account_type': 'income',
            'company_ids': [Command.set(company.ids)],
        })
        receivable = env['account.account'].create({
            'name': 'QA Receivable', 'code': 'Q29502', 'account_type': 'asset_receivable',
            'reconcile': True, 'company_ids': [Command.set(company.ids)],
        })
        order.partner_id.property_account_receivable_id = receivable
        journal = env['account.journal'].create({
            'name': 'QA Export Sales', 'code': 'Q295', 'type': 'sale',
            'company_id': company.id, 'default_account_id': income.id,
        })
        company.write({'step_export_sale_journal_id': journal.id, 'step_export_income_account_id': income.id})
        product = order.order_line.product_id
        product.property_account_income_id = income
        second = order.copy({'export_folio': 258, 'step_export_shipment_id': False, 'date_order': '2026-11-02 16:00:00'})
        ordinary = order.copy({'step_export_sale': False, 'step_export_shipment_id': False, 'step_box_pricing': False})
        second.action_confirm()
        ordinary.action_confirm()
        orders = order | second | ordinary
        for line in orders.order_line:
            line.qty_delivered = line.product_uom_qty
            self.assertGreater(line.qty_to_invoice, 0)
        invoices = orders._create_invoices()
        self.assertEqual(len(invoices), 3)
        invoice = invoices.filtered(lambda move: move.export_folio_sale_order_id == order)
        self.assertEqual(invoice.export_folio_sale_order_id, order)
        self.assertEqual(invoice.invoice_line_ids.analytic_distribution, expected)
        invoice.invoice_line_ids.analytic_distribution = {str(other_account.id): 100}
        invoice.action_post()
        self.assertEqual(invoice.state, 'posted')
        self.assertEqual(invoice.invoice_line_ids.analytic_distribution, expected)
        analytic_lines = invoice.invoice_line_ids.analytic_line_ids
        for account_to_check in env['account.analytic.account'].browse(managed) | other_account:
            field = account_to_check.plan_id._column_name()
            self.assertEqual(analytic_lines.mapped(field), account_to_check)

    def test_export_analytics_requires_unique_season_and_can_be_disabled(self):
        shipment, order = self.sample()
        self._prepare_export_analytics_sale(order, shipment.species_id)
        order.date_order = '2045-11-02 16:00:00'
        with self.assertRaisesRegex(ValidationError, 'temporada única'), self.env.cr.savepoint():
            order.action_confirm()
        self.assertEqual(order.state, 'draft')
        order.company_id.export_auto_analytic = False
        order.action_confirm()
        self.assertEqual(order.state, 'sale')
        self.assertFalse(order.export_analytic_season_id)

    def _prepare_export_analytics_sale(self, order, species):
        product = order.order_line.product_id
        product.write({'type': 'service', 'invoice_policy': 'order', 'step_export_species_id': species.id})
        order.order_line.product_packaging_id = order.env['product.packaging'].create({
            'name': 'QA Analytic Export Box', 'product_id': product.id, 'qty': 1,
            'step_packaging_group': 'export', 'step_export_kg_per_box': 1.5,
        })
        order.order_line.product_uom_qty = 2

    def test_recovers_legacy_account_and_creates_for_draft_as_salesperson(self):
        shipment, source = self.sample()
        user = new_test_user(shipment.env, login='qa-t294-export-sales',
            groups='sales_team.group_sale_salesman', company_id=source.company_id.id,
            company_ids=[Command.set(source.company_id.ids)])
        orders = shipment.env['sale.order'].with_user(user)
        legacy = shipment.env['account.analytic.account'].create({
            'name': 'M0260', 'company_id': shipment.company_id.id,
            'plan_id': source.export_analytic_account_id.plan_id.id,
        })
        values = {'company_id': shipment.company_id.id, 'partner_id': source.partner_id.id,
                  'user_id': user.id, 'step_export_sale': True}
        existing = orders.create(dict(values, export_folio=260))
        draft = orders.create(values)
        self.assertFalse(draft.sudo().export_analytic_account_id)
        draft.write({'export_folio': 261})
        account = draft.sudo().export_analytic_account_id
        self.assertEqual(existing.sudo().export_analytic_account_id, legacy)
        self.assertEqual((account.name, account.company_id, draft.state),
                         ('261', shipment.company_id, 'draft'))
        draft.write({'export_folio': 261})
        self.assertEqual(draft.sudo().export_analytic_account_id, account)
        with self.assertRaises(AccessError):
            draft.write({'export_analytic_account_id': legacy.id})

    def test_folio_uses_the_native_receiver_when_contacts_have_the_same_name(self):
        shipment, order = self.sample()
        source = order.copy({'export_folio': 258, 'step_export_shipment_id': False})
        duplicate = shipment.env['res.partner'].create({
            'name': order.partner_id.name, 'step_export_receiver': True,
        })
        values = shipment.copy_data({
            'folio_sale_order_id': source.id,
            'receiver_id': duplicate.id,
            'line_ids': [Command.create(line) for line in shipment.line_ids.copy_data()],
        })[0]
        model = shipment.env['step.export.export']
        with self.assertRaisesRegex(ValidationError, 'mismo recibidor'), self.env.cr.savepoint():
            model.create(dict(values))
        draft = model.new({'company_id': shipment.company_id.id, 'sales_program_id': shipment.sales_program_id.id,
                           'receiver_id': duplicate.id, 'folio_sale_order_id': source.id})
        draft._onchange_folio_receiver()
        self.assertEqual(draft.receiver_id, source.partner_id)
        saved = model.create(dict(values, receiver_id=draft.receiver_id.id))
        self.assertEqual(saved.shipment_number, '258')
        self.assertEqual(saved.provision_analytic_account_id, source.export_analytic_account_id)
        self.assertNotEqual(saved.provision_analytic_account_id, shipment.provision_analytic_account_id)
        saved.action_validate_shipment()
        self.assertEqual(saved.state, 'validated')

    @mute_logger('odoo.sql_db')
    def test_folio_unique_and_frozen(self):
        shipment,order=self.sample()
        with self.assertRaises(IntegrityError),self.env.cr.savepoint():
            order.copy({'export_folio':257})
        with self.assertRaises(UserError):order.export_folio=258
        with self.assertRaises(UserError):order.name='258'
        with self.assertRaises(UserError):shipment.shipment_number='258'
        with self.assertRaises(ValidationError):
            order.copy({'export_folio':256})
        with self.assertRaises(ValidationError):
            shipment.copy({'folio_sale_order_id':False})

    def test_company_rules_and_effective_form(self):
        shipment,order=self.sample()
        user=new_test_user(shipment.env,login='qa-t81-export-operator',groups='sales_team.group_sale_salesman',company_id=shipment.company_id.id,company_ids=[Command.set(shipment.company_id.ids)])
        order.user_id=user
        record=shipment.with_user(user)
        arch=etree.fromstring(record.get_view(view_id=record.env.ref('step_export.view_step_export_export_form').id,view_type='form')['arch'].encode())
        for name in ('booking','freight_payment','documentation_ids','freight_ids','quality_id','folio_sale_order_id'):
            self.assertTrue(arch.xpath('.//field[@name="%s"]'%name))
        record.documentation_ids[0].status='received'
        other=new_test_user(self.env,login='qa-t81-other-company',groups='stock.group_stock_user',company_id=self.env.company.id,company_ids=[Command.set(self.env.company.ids)])
        with self.assertRaises(AccessError):
            shipment.documentation_ids.with_user(other).with_context(allowed_company_ids=other.company_ids.ids).read(['kind'])
