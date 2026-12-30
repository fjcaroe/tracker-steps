from datetime import date

from odoo import Command
from odoo.tests import TransactionCase, tagged
from odoo.exceptions import ValidationError


@tagged('post_install', '-at_install')
class DashboardCase(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        if 'step_packing_warehouse_id' in cls.company._fields:
            cls.company.write({'step_packing_warehouse_id': False, 'step_packing_fruit_location_id': False,
                               'step_packing_material_location_id': False})
        cls.warehouse = cls.env['stock.warehouse'].search([('company_id', '=', cls.company.id)], limit=1)
        cls.location = cls.warehouse.lot_stock_id
        cls.producer = cls.env['res.partner'].create({'name': 'QA T201 productor'})
        cls.species = cls.env['step.especie'].create({'name': 'QA T201 especie', 'type_especie': 'frutal', 'group_especie': 'fruta_h'})
        group = cls.env['step.grupo.variedad'].create({'name': 'QA T201 grupo', 'especie_id': cls.species.id})
        cls.variety = cls.env['step.variedad'].create({'name': 'QA T201 variedad', 'cod_variedad': 'T201',
            'especie_id': cls.species.id, 'grupo_variedad_id': group.id})
        cls.raw = cls.env['product.product'].create({'name': 'QA T201 granel', 'is_storable': True, 'weight': 1, 'grupo_labor': 'pack'})
        cls.finished = cls.env['product.product'].create({'name': 'QA T201 exportación', 'is_storable': True, 'weight': 5, 'grupo_labor': 'pack'})
        cls.carton = cls.env['product.product'].create({'name': 'QA T201 cartón', 'is_storable': True, 'grupo_labor': 'pack'})
        cls.dashboard = cls.env['step.packing.order']

    def tag(self, kilos=100, kind='C', state='validated', day='2001-06-10', company=None):
        company = company or self.company
        tag = self.env['stock.quant.package'].with_company(company).create({
            'is_fruit_tag': True, 'step_tag_kind': kind, 'company_id': company.id,
            'step_packing_result': 'export' if kind == 'E' else False,
            'step_producer_id': self.producer.id, 'especie_id': self.species.id,
            'variedad_id': self.variety.id, 'received_at': day + ' 12:00:00',
            'step_tag_line_ids': [Command.create({'producer_id': self.producer.id,
                'product_id': self.finished.id if kind == 'E' else self.raw.id,
                'quantity': kilos / 5 if kind == 'E' else kilos,
                'boxes': kilos / 5 if kind == 'E' else kilos, 'kilos': kilos})]})
        if state == 'validated':
            tag.action_step_validate_tag()
        elif state != 'created':
            tag.step_tag_state = state
        return tag

    def panel(self, **kwargs):
        values = dict(period='custom', date_from='2001-06-01', date_to='2001-06-30', species_id=self.species.id)
        values.update(kwargs)
        return self.dashboard.get_dashboard_data(**values)

    def test_seven_metrics_use_real_kilos_exclude_drafts_void_and_national(self):
        raw = self.tag(150)
        self.tag(80, 'E')
        self.tag(999, state='created')
        self.tag(888, state='void')
        self.tag(777, kind='N')
        result = self.panel()
        self.assertEqual([result['kpis'][key] for key in ('open_productions', 'received_kg',
            'processed_kg', 'stock_input_kg', 'export_kg', 'shipped_kg', 'stock_export_kg')], [0,150,0,150,80,0,80])
        self.assertEqual(result['actions']['received_kg']['domain'], [('id', 'in', raw.ids)])
        self.assertEqual(result['kpis']['packing_export_kg'], 0)
        self.assertEqual(result['kpis']['received_export_kg'], 0)

    def test_date_bounds_and_empty_result(self):
        self.tag(10, day='2001-06-01')
        self.tag(20, day='2001-06-30')
        self.tag(99, day='2001-07-01')
        self.assertEqual(self.panel()['kpis']['received_kg'], 30)
        self.assertEqual(self.panel(date_from='2000-01-01', date_to='2000-01-31')['kpis']['received_kg'], 0)

    def test_active_company_not_union_of_checked_companies(self):
        other = self.env['res.company'].create({'name': 'QA T201 otra empresa'})
        own = self.tag(25)
        foreign = self.tag(900, company=other)
        result = self.dashboard.with_context(allowed_company_ids=[self.company.id, other.id]).get_dashboard_data(
            period='custom', date_from='2001-06-01', date_to='2001-06-30', species_id=self.species.id)
        self.assertEqual(result['kpis']['received_kg'], 25)
        self.assertEqual(result['actions']['received_kg']['domain'], [('id', 'in', own.ids)])
        self.assertNotEqual(own.company_id, foreign.company_id)

    def test_unassigned_package_without_company_trace_is_not_counted(self):
        self.tag(25)
        unassigned = self.tag(900)
        self.env.cr.execute('UPDATE stock_quant_package SET company_id=NULL, step_packing_company_id=NULL WHERE id=%s', [unassigned.id])
        unassigned.invalidate_recordset()
        self.env['step.packing.production'].create({'date':'2001-06-10', 'fruit_species_id':self.species.id,
            'step_packing_input_tag_ids':[Command.set(unassigned.ids)]})
        self.assertEqual(self.panel()['kpis']['received_kg'],25)
        self.assertEqual(self.panel()['kpis']['stock_input_kg'],25)

    def test_receipt_utc_is_compared_in_user_timezone(self):
        tag = self.tag(10, state='created')
        tag.received_at = '2001-06-01 02:00:00'
        tag.action_step_validate_tag()
        panel = self.dashboard.with_context(tz='America/Santiago').get_dashboard_data(
            period='custom', date_from='2001-06-01', date_to='2001-06-30', species_id=self.species.id)
        self.assertEqual(panel['kpis']['received_kg'], 0)

    def test_bad_filters_are_rejected(self):
        for kwargs in ({'period':'invalid'}, {'date_from':'no'}, {'date_from':'2001-07-01'},
                       {'date_to':False}, {'species_id':'x'}):
            with self.assertRaises(ValidationError):
                self.panel(**kwargs)

    def test_period_presets_and_season(self):
        self.tag(10)
        day = self.dashboard.get_dashboard_data('day')['filters']
        anchor = date.fromisoformat(day['date_from'])
        self.assertEqual(day['date_from'], day['date_to'])
        week = self.dashboard.get_dashboard_data('week')['filters']
        self.assertEqual(date.fromisoformat(week['date_from']).weekday(), 0)
        self.assertEqual((date.fromisoformat(week['date_to']) - date.fromisoformat(week['date_from'])).days, 6)
        self.assertEqual(self.dashboard.get_dashboard_data('month')['filters']['date_from'], anchor.replace(day=1).isoformat())
        self.env['step.temporada'].create({'name':'QA T201 temporada', 'start_date':anchor.replace(month=1,day=1),
            'end_date':anchor.replace(month=12,day=31), 'company_ids':[Command.set(self.company.ids)]})
        self.assertTrue(self.dashboard.get_dashboard_data('season')['filters']['date_from'])

    def test_open_orders_and_recent_rows_apply_date_and_species(self):
        self.tag(10)
        current = self.env['step.packing.production'].create({'date':'2001-06-10', 'fruit_species_id':self.species.id})
        self.env['step.packing.production'].create({'date':'2000-06-10', 'fruit_species_id':self.species.id})
        result = self.panel()
        self.assertEqual(result['kpis']['open_productions'], 1)
        self.assertEqual([p['id'] for p in result['recent_productions']], current.ids)
        self.assertIsNone(result['recent_productions'][0]['export_percent'])
        self.assertIsNone(result['recent_productions'][0]['loss_percent'])

    def test_real_repack_does_not_double_receipts(self):
        source = self.tag(100)
        self.env['stock.quant']._update_available_quantity(self.raw, self.location, 100, package_id=source)
        targets = self.env['stock.quant.package']
        for index in range(2):
            targets |= targets.create({'is_fruit_tag':True, 'step_tag_kind':'C',
                'especie_id':self.species.id,'variedad_id':self.variety.id,'step_producer_id':self.producer.id})
        repack = self.env['step.packing.repack'].create({'line_ids': [Command.create({
            'source_package_id':source.id, 'target_package_id':target.id, 'producer_id':self.producer.id,
            'product_id':self.raw.id, 'quantity':qty, 'boxes':qty, 'kilos':qty})
            for target,qty in zip(targets,[60,40])]})
        repack.action_validate()
        result = self.panel()
        self.assertEqual(source.step_tag_state, 'repalletized')
        self.assertEqual(result['kpis']['received_kg'],100)
        self.assertEqual(result['kpis']['stock_input_kg'],100)
        self.assertEqual(set(result['actions']['stock_input_kg']['domain'][0][2]),set(targets.ids))
        self.env.cr.execute('UPDATE stock_quant_package SET company_id=NULL, step_packing_company_id=NULL WHERE id=%s', [source.id])
        source.invalidate_recordset()
        self.assertFalse(source.company_id)
        self.assertEqual(self.panel()['kpis']['received_kg'],100)
        self.assertEqual(self.panel()['kpis']['stock_input_kg'],100)

    def test_real_close_and_dispatch_keep_event_dates(self):
        incoming = self.tag(100)
        self.env['stock.quant']._update_available_quantity(self.raw, self.location, 100, package_id=incoming)
        ot = self.env['step.packing.production'].create({'date':'2001-06-15', 'raw_product_id':self.raw.id,
            'fruit_grower_id':self.producer.id, 'fruit_species_id':self.species.id,
            'fruit_variety_id':self.variety.id,'step_packing_input_tag_ids':[Command.set(incoming.ids)]})
        export = self.tag(80,'E',state='created')
        ot.step_packing_output_tag_ids = export
        self.env['mrp.bom'].create({'product_tmpl_id':self.finished.product_tmpl_id.id,
            'product_qty':1,'bom_line_ids':[Command.create({'product_id':self.carton.id,'product_qty':1})]})
        self.env['stock.quant']._update_available_quantity(self.carton,self.location,20)
        ot.action_step_packing_validate()
        ot.action_prepare_materials()
        ot.action_approve_materials()
        ot.action_step_packing_close()
        result = self.panel()
        self.assertEqual([result['kpis'][k] for k in ('received_kg','processed_kg','stock_input_kg','export_kg','stock_export_kg')],[100,100,0,80,80])
        self.assertEqual(result['kpis']['packing_export_kg'], 80)
        self.assertEqual(result['kpis']['received_export_kg'], 0)
        self.assertEqual(result['actions']['packing_export_kg']['domain'], [('id', 'in', ot.ids)])
        self.assertEqual(result['actions']['processed_kg']['domain'], [('id', 'in', ot.ids)])
        self.assertEqual(result['actions']['packing_export_kg']['res_model'], 'step.packing.production')
        row = result['recent_productions'][0]
        self.assertEqual((row['species'], row['variety']), (self.species.display_name, self.variety.display_name))
        self.assertEqual((row['input_kg'], row['export_kg'], row['loss_kg']), (100, 80, 20))
        self.assertEqual((row['export_percent'], row['loss_percent']), (80, 20))
        self.env.cr.execute('UPDATE stock_quant_package SET company_id=NULL, step_packing_company_id=NULL WHERE id=%s', [incoming.id])
        incoming.invalidate_recordset()
        self.assertFalse(incoming.company_id)
        self.assertEqual(self.panel()['kpis']['received_kg'],100)
        self.assertEqual(self.panel()['kpis']['processed_kg'],100)
        self.assertEqual(self.panel(date_from='2001-06-15',date_to='2001-06-15')['kpis']['processed_kg'],100)
        self.assertEqual(self.panel(date_from='2001-06-10',date_to='2001-06-10')['kpis']['processed_kg'],0)
        from odoo.addons.step_packing_operations.models.material_tools import create_stock_transfer
        destination = self.producer.with_company(self.company).property_stock_customer
        picking = create_stock_transfer(ot,self.warehouse,self.location,destination,[(self.finished,16,export,False)])
        picking.move_line_ids.write({'date':'2001-06-20 12:00:00'})
        export.step_tag_state = 'dispatched'
        self.assertEqual(self.panel()['kpis']['shipped_kg'],80)
        self.assertEqual(self.panel()['kpis']['stock_export_kg'],0)
        self.assertEqual(self.panel(date_from='2001-06-10',date_to='2001-06-19')['kpis']['shipped_kg'],0)
        export.step_tag_state = 'liquidated'
        self.assertEqual(self.panel()['kpis']['shipped_kg'],80)

    def test_processing_totals_follow_order_history_not_current_package_balance(self):
        incoming = self.tag(100)
        self.env['stock.quant']._update_available_quantity(self.raw, self.location, 100, package_id=incoming)
        output = self.tag(80, 'E', state='created')
        ot = self.env['step.packing.production'].create({
            'date': '2001-06-15', 'raw_product_id': self.raw.id,
            'fruit_grower_id': self.producer.id, 'fruit_species_id': self.species.id,
            'fruit_variety_id': self.variety.id, 'step_packing_input_tag_ids': [Command.set(incoming.ids)],
            'step_packing_output_tag_ids': [Command.set(output.ids)],
        })
        self.env['mrp.bom'].create({'product_tmpl_id': self.finished.product_tmpl_id.id,
            'product_qty': 1, 'bom_line_ids': [Command.create({'product_id': self.carton.id, 'product_qty': 1})]})
        self.env['stock.quant']._update_available_quantity(self.carton, self.location, 20)
        ot.action_step_packing_validate()
        ot.action_prepare_materials()
        ot.action_approve_materials()
        ot.action_step_packing_close()
        if 'excel_initial_kilos' in output.step_tag_line_ids._fields:
            # Simulate the residual detail persisted by partial repacking.
            # The native production balance retains the original 80 kg.
            from odoo.addons.step_packing_producer_change.models.repack_excel import IMPORT
            line = output.step_tag_line_ids
            output.with_context(_repack_excel=IMPORT)._excel_reduce_balance({
                line.id: (line.quantity / 2, line.boxes / 2, line.kilos / 2)})
            self.assertEqual(output.step_actual_kg, 40)
        result = self.panel()
        self.assertEqual(result['kpis']['processed_kg'], ot.step_packing_input_kg)
        self.assertEqual(result['kpis']['packing_export_kg'], 80)
        for key in ('processed_kg', 'packing_export_kg'):
            self.assertEqual(result['actions'][key]['res_model'], 'step.packing.production')
            self.assertEqual(result['actions'][key]['domain'], [('id', 'in', ot.ids)])
        self.assertEqual(self.panel(date_from='2001-06-16')['kpis']['packing_export_kg'], 0)

    def test_packed_receipt_kilos_use_validated_receipt_and_its_own_date(self):
        self.company.step_fruit_inventory_enabled = True
        self.producer.is_productor = True
        farm = self.env['step.fundo'].create({
            'name': 'QA T272 fundo', 'partner_id': self.producer.id,
            'company_id': self.company.id, 'sdp_code': 'T272-QA',
        })
        tag = self.tag(55, 'E', state='created', day='2001-05-20')
        incoming = self.warehouse.in_type_id
        receipt = self.env['stock.picking'].create({
            'partner_id': self.producer.id, 'picking_type_id': incoming.id,
            'location_id': incoming.default_location_src_id.id, 'location_dest_id': self.location.id,
            'step_fruit_reception_kind': 'packed', 'fruit_fundo_id': farm.id,
            'fruit_species_id': self.species.id, 'fruit_variety_id': self.variety.id,
            'step_fruit_gross_kg': 55,
            'fruit_tag_line_ids': [Command.create({
                'tag_number': tag.name, 'package_id': tag.id, 'product_id': self.finished.id,
                'quantity': 11, 'kilos': 55, 'box_count': 11, 'variety_id': self.variety.id,
            })],
        })
        self.assertEqual(self.panel(species_id=0)['kpis']['received_export_kg'], 0)
        receipt.action_prepare_fruit_stock()
        receipt.button_validate()
        self.assertEqual(receipt.state, 'done')
        receipt.date_done = '2001-06-11 12:00:00'
        result = self.panel(date_from='2001-06-11', date_to='2001-06-11')
        self.assertEqual(result['kpis']['received_export_kg'], 55)
        self.assertEqual(result['kpis']['packing_export_kg'], 0)
        self.assertEqual(result['actions']['received_export_kg']['domain'], [('id', 'in', tag.ids)])
        self.assertEqual(self.panel(date_from='2001-06-12')['kpis']['received_export_kg'], 0)

    def test_partial_packed_conversion_reclassifies_receipt_kilos_and_drilldown(self):
        if 'step_packed_conversion_of_id' not in self.env['stock.picking']._fields:
            self.skipTest('Packed-to-process conversion is not installed')
        self.company.step_fruit_inventory_enabled = True
        self.producer.is_productor = True
        farm = self.env['step.fundo'].create({'name': 'QA393 panel fundo',
            'partner_id': self.producer.id, 'company_id': self.company.id})
        first, second = self.tag(55, 'E', state='created'), self.tag(45, 'E', state='created')
        incoming = self.warehouse.in_type_id
        receipt = self.env['stock.picking'].create({
            'partner_id': self.producer.id, 'picking_type_id': incoming.id,
            'location_id': incoming.default_location_src_id.id, 'location_dest_id': self.location.id,
            'step_fruit_reception_kind': 'packed', 'fruit_fundo_id': farm.id,
            'fruit_species_id': self.species.id, 'fruit_variety_id': self.variety.id,
            'step_fruit_gross_kg': 100,
            'fruit_tag_line_ids': [Command.create({
                'tag_number': tag.name, 'package_id': tag.id, 'product_id': self.finished.id,
                'quantity': kilos / 5, 'kilos': kilos, 'box_count': kilos / 5, 'variety_id': self.variety.id,
            }) for tag, kilos in ((first, 55), (second, 45))],
        })
        receipt.action_prepare_fruit_stock()
        receipt.button_validate()
        receipt.date_done = '2001-06-11 12:00:00'
        before = self.panel(date_from='2001-06-11', date_to='2001-06-11')
        self.assertEqual(before['kpis']['received_export_kg'], 100)
        kg = self.env.ref('uom.product_uom_kgm')
        product = self.env['product.product'].create({'name': 'QA393 panel granel', 'is_storable': True,
            'uom_id': kg.id, 'uom_po_id': kg.id, 'step_export_species_id': self.species.id, 'standard_price': 0})
        packaging = self.env['product.packaging'].create({'name': 'QA393 panel envase', 'product_id': product.id,
            'qty': 5, 'step_packaging_group': 'harvest'})
        action = receipt.action_step_convert_packed()
        wizard = self.env[action['res_model']].browse(action['res_id'])
        wizard.write({'product_id': product.id, 'packaging_id': packaging.id, 'reason': 'QA393 conversión parcial'})
        wizard.line_ids.filtered(lambda row: row.receipt_line_id.package_id == first).selected = True
        bulk = self.env['stock.picking'].browse(wizard.action_apply()['res_id'])
        # Also exercise the panel independently of the installed conversion
        # version, including historical conversions with corrected dates.
        bulk.date_done = receipt.date_done
        converted = bulk.fruit_tag_line_ids.package_id
        data = self.panel(date_from='2001-06-11', date_to='2001-06-11')
        self.assertEqual(data['kpis']['received_export_kg'], 45)
        self.assertEqual(data['kpis']['received_kg'], 55)
        self.assertEqual(data['actions']['received_export_kg']['domain'], [('id', 'in', second.ids)])
        self.assertEqual(data['actions']['received_kg']['domain'], [('id', 'in', converted.ids)])
        self.assertEqual(data['kpis']['packing_export_kg'], 0)
        self.assertEqual(data['kpis']['export_kg'], 45)

    def test_missing_shipment_date_is_explicit_and_readonly(self):
        tag = self.tag(50,'E',state='dispatched')
        before = tag.read(['step_tag_state','write_date','step_actual_kg'])
        result = self.panel()
        self.assertGreaterEqual(result['undated_shipments'],1)
        self.assertEqual(result['kpis']['shipped_kg'],0)
        self.assertEqual(tag.read(['step_tag_state','write_date','step_actual_kg']),before)
