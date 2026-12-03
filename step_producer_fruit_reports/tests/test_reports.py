from uuid import uuid4
from datetime import datetime
from odoo import Command
from odoo.tests.common import TransactionCase, new_test_user, tagged
from odoo.exceptions import AccessError
from odoo.tools import mute_logger
from psycopg2 import IntegrityError


@tagged('post_install', '-at_install')
class FruitReportsCase(TransactionCase):
    def sample(self, kind='process', done=True, with_caliber=False):
        env=self.env(context=dict(self.env.context,no_reset_password=True,tracking_disable=True,mail_create_nosubscribe=True))
        company=env.company
        company.step_fruit_inventory_enabled=True
        producer=env['res.partner'].create({'name':'QA T70-T72 producer','is_productor':True})
        fundo=env['step.fundo'].create({'name':'QA T70-T72 farm','partner_id':producer.id,'company_id':company.id})
        species=env['step.especie'].create({'name':'QA T70-T72 fruit','type_especie':'frutal','group_especie':'baya','sag_code':'SAG-QA','base_boxes_per_pallet':60})
        group=env['step.grupo.variedad'].create({'name':'QA T70-T72 group','especie_id':species.id})
        variety=env['step.variedad'].create({'name':'QA T70-T72 variety','cod_variedad':'QA-7072','especie_id':species.id,'grupo_variedad_id':group.id})
        season=env['step.temporada'].create({'name':'QA T70-T72 season'})
        product=env['product.product'].create({'name':'QA T70-T72 fruit','is_storable':True,'weight':5,'tracking':'lot'})
        packaging=env['product.packaging'].create({'name':'QA T70-T72 packaging','product_id':product.id,'qty':1})
        warehouse=env['stock.warehouse'].search([('company_id','=',company.id)],limit=1)
        if not warehouse:warehouse=env['stock.warehouse'].create({'name':'QA FRUIT WH','code':uuid4().hex[:5].upper(),'company_id':company.id})
        lot=env['stock.lot'].create({'name':'QA-LOT-'+uuid4().hex[:8],'product_id':product.id,'company_id':company.id})
        tags=env['stock.quant.package'].create([{'name':'QA-TAG-'+uuid4().hex[:8],'is_fruit_tag':True,'step_tag_kind':'C' if kind=='process' else 'E'} for n in (1,2)])
        caliber = env['step.packing.fruit.caliber'].create({'name': 'QA calibre'}) if with_caliber else False
        picking=env['stock.picking'].create({'partner_id':producer.id,'picking_type_id':warehouse.in_type_id.id,
            'location_id':warehouse.in_type_id.default_location_src_id.id,'location_dest_id':warehouse.lot_stock_id.id,
            'step_fruit_reception_kind':kind,'fruit_fundo_id':fundo.id,'fruit_species_id':species.id,'fruit_variety_id':variety.id,
            'fruit_season_id':season.id,'fruit_lot':'QA DECLARED LOT','step_fruit_gross_kg':150,
            'fruit_tag_line_ids':[Command.create({'tag_number':tag.name,'package_id':tag.id,'product_id':product.id,
                'packaging_id':packaging.id,'stock_lot_id':lot.id,'uom_id':product.uom_id.id,'quantity':qty,'kilos':qty*5,
                'box_count':qty,'caliber_id': caliber.id if caliber and qty == 10 else False}) for tag,qty in zip(tags,(10,20))]})
        if done:
            if kind == 'process':
                # Full installed flow: one native operation, split into two tarjas.
                move = env['stock.move'].create({'name':'QA T152 recepción', 'picking_id':picking.id,
                    'product_id':product.id, 'product_uom':product.uom_id.id, 'product_uom_qty':30,
                    'product_packaging_id':packaging.id, 'location_id':picking.location_id.id,
                    'location_dest_id':picking.location_dest_id.id})
                move._action_confirm(merge=False); move.quantity=30
            else:
                picking.action_prepare_fruit_stock()
        # Newly prepared moves supply their own dates. Schedule after creating
        # them so the picking retains the planned date when it is validated.
        picking.scheduled_date = datetime(2026,11,24,15)
        if done:
            picking.flush_recordset(['scheduled_date'])
            picking.button_validate()
            assert picking.state=='done'
            picking.date_done = datetime(2026,12,3,15)
        env.flush_all()
        return picking

    def rows(self,picking):
        self.env.flush_all()
        return self.env['step.fruit.reception.report'].search([('picking_id','=',picking.id)])

    def test_process_and_packed_receipt_totals_and_dimensions(self):
        for kind in ('process','packed'):
            picking=self.sample(kind, with_caliber=kind == 'packed');rows=self.rows(picking)
            self.assertEqual(len(rows),2)
            self.assertEqual(sum(rows.mapped('packaging_qty')),30)
            self.assertEqual(sum(rows.mapped('kilos')),150)
            self.assertEqual(set(rows.mapped('reception_kind')),{kind})
            self.assertEqual(rows.product_id,picking.fruit_tag_line_ids.product_id)
            self.assertEqual(rows.packaging_id,picking.fruit_tag_line_ids.packaging_id)
            self.assertEqual(rows.lot_id,picking.fruit_tag_line_ids.stock_lot_id)
            self.assertEqual(rows.producer_id,picking.fruit_fundo_id.partner_id)
            self.assertEqual(rows.season_id,picking.fruit_season_id)
            self.assertEqual(rows.variety_id,picking.fruit_variety_id)
            expected_date = picking.scheduled_date
            self.assertEqual(set(rows.mapped('reception_date')), {expected_date})
            groups = rows.with_context(tz='America/Santiago').read_group(
                [('picking_id', '=', picking.id), ('state', '=', 'done')],
                ['packaging_qty:sum', 'kilos:sum'], ['reception_date:day'],
            )
            self.assertEqual(len(groups), 1)
            self.assertEqual(groups[0]['__range']['reception_date:day']['from'][:10],
                             expected_date.date().isoformat())
            self.assertEqual((groups[0]['packaging_qty'], groups[0]['kilos']), (30, 150))
            months = rows.with_context(tz='America/Santiago').read_group(
                [('picking_id', '=', picking.id), ('state', '=', 'done')],
                ['packaging_qty:sum', 'kilos:sum'], ['reception_date:month'],
            )
            self.assertEqual(len(months), 1)
            self.assertEqual(months[0]['__range']['reception_date:month']['from'][:10], '2026-11-01')
            self.assertEqual((months[0]['packaging_qty'], months[0]['kilos']), (30, 150))
            if kind == 'packed':
                caliber = picking.fruit_tag_line_ids.caliber_id
                self.assertTrue(caliber)
                self.assertEqual(rows.caliber_id, caliber)
                by_caliber = rows.read_group([('id', 'in', rows.ids)],
                                             ['packaging_qty:sum', 'kilos:sum'], ['caliber_id'])
                totals = {group['caliber_id'][0] if group['caliber_id'] else False:
                          (group['packaging_qty'], group['kilos']) for group in by_caliber}
                self.assertEqual(totals, {caliber.id: (10, 50), False: (20, 100)})

    def test_pending_receipts_are_separate_from_done(self):
        picking=self.sample(done=False);rows=self.rows(picking)
        self.assertEqual(len(rows),2)
        self.assertFalse(self.env['step.fruit.reception.report'].search([('picking_id','=',picking.id),('state','=','done')]))
        picking.fruit_tag_line_ids[0].kilos=45;self.env.flush_all();rows.invalidate_recordset()
        self.assertEqual(sum(rows.mapped('kilos')),145)

    def clear_legacy_tag_lot(self, line):
        # Simulate a historical tag without its own lot. Current completed tags
        # cannot be edited directly through the normal reception flow.
        line.flush_recordset(['stock_lot_id'])
        self.env.cr.execute(
            "UPDATE step_packing_picking_tag_line SET stock_lot_id = NULL WHERE id = %s",
            [line.id],
        )
        line.invalidate_recordset(['stock_lot_id'])

    def test_multiple_stock_lines_do_not_duplicate_tag_quantities(self):
        picking=self.sample();line=picking.fruit_tag_line_ids[0]
        move_line=picking.move_line_ids.filtered(lambda row:row.result_package_id==line.package_id)[0]
        move_line.quantity-=1
        move_line.copy({'quantity':1})
        self.assertEqual(sum(picking.move_line_ids.mapped('quantity')),30)
        self.clear_legacy_tag_lot(line)
        self.env.flush_all()
        rows=self.rows(picking)
        self.assertEqual(len(rows),2);self.assertEqual(sum(rows.mapped('kilos')),150)
        self.assertTrue(rows.filtered(lambda row:row.tag_line_id==line).lot_id)

    def test_ambiguous_lots_are_not_guessed(self):
        picking=self.sample();line=picking.fruit_tag_line_ids[0]
        self.clear_legacy_tag_lot(line)
        lot=self.env['stock.lot'].create({'name':'QA-LOT-OTHER','product_id':line.product_id.id,'company_id':picking.company_id.id})
        move_line=picking.move_line_ids.filtered(lambda row:row.result_package_id==line.package_id)[0]
        move_line.quantity-=1
        move_line.copy({'quantity':1,'lot_id':lot.id})
        self.assertEqual(sum(picking.move_line_ids.mapped('quantity')),30)
        self.env.flush_all();row=self.rows(picking).filtered(lambda row:row.tag_line_id==line)
        self.assertTrue(row.ambiguous_lot);self.assertFalse(row.lot_id)
        self.assertEqual(row.kilos,50)

    def test_company_rule_and_read_only_permissions(self):
        picking=self.sample();rows=self.rows(picking)
        ctx=dict(self.env.context,no_reset_password=True)
        user=new_test_user(self.env(context=ctx),login='qa-fruit-reader',groups='stock.group_stock_user',company_id=picking.company_id.id,company_ids=[Command.set(picking.company_id.ids)])
        with self.assertRaises(AccessError):rows.with_user(user).write({'kilos':0})
        other=self.env['res.company'].create({'name':'QA fruit other'})
        outsider=new_test_user(self.env(context=ctx),login='qa-fruit-other',groups='stock.group_stock_user',company_id=other.id,company_ids=[Command.set(other.ids)])
        self.assertFalse(rows.with_user(outsider).with_context(allowed_company_ids=other.ids).search([('id','in',rows.ids)]))

    def test_species_fields_are_persisted_and_nonnegative(self):
        picking=self.sample();species=picking.fruit_species_id
        self.assertEqual(species.sag_code,'SAG-QA');self.assertEqual(species.base_boxes_per_pallet,60)
        with mute_logger('odoo.sql_db'),self.assertRaises(IntegrityError),self.env.cr.savepoint():species.base_boxes_per_pallet=-1

    def test_stock_profile_can_consult_the_eight_shared_masters(self):
        user=new_test_user(self.env(context=dict(self.env.context,no_reset_password=True)),login='qa-fruit-catalogs',groups='stock.group_stock_manager',company_id=self.env.company.id,company_ids=[Command.set(self.env.company.ids)])
        visible=self.env['ir.ui.menu'].with_user(user)._visible_menu_ids()
        for key in ('species','variety_group','variety','caliber_group','caliber','category','quality','color'):
            menu=self.env.ref('step_producer_fruit_reports.config_'+key)
            self.assertIn(menu.id,visible,key)
            self.env[menu.action.res_model].with_user(user).search([],limit=1)
        for name in ('step.management.caliber.group','step.management.fruit.caliber','step.management.fruit.category'):
            self.assertFalse(self.env[name].with_user(user).has_access('write'))
