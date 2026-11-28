from lxml import etree

from odoo import Command
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import TransactionCase, tagged, new_test_user


@tagged('post_install', '-at_install')
class FruitMastersCase(TransactionCase):
    def species(self):
        return self.env['step.especie'].create([
            {'name': 'QA247 Cerezas', 'type_especie': 'frutal', 'group_especie': 'fruta_h'},
            {'name': 'QA247 Ciruelas', 'type_especie': 'frutal', 'group_especie': 'fruta_h'},
        ])

    def test_color_species_group_and_legacy_rgb(self):
        species = self.species()
        group = self.env['step.fruit.color.group'].create({'code': 'QA247-D', 'name': 'Dark'})
        color = self.env['step.fruit.color'].create({'code': '2', 'name': 'QA247 Caoba'})
        identity, owner = color.id, color.company_id
        color.write({'species_ids': [Command.set(species.ids)], 'color_group_id': group.id})
        self.assertEqual(color.id, identity)
        self.assertEqual(color.code, '2')
        self.assertEqual(color.company_id, owner)
        self.assertEqual(color.species_ids, species)
        self.assertEqual(color.color_group_id, group)
        self.assertEqual(color.fields_get(['code'])['code']['string'], 'Código RGB')
        with self.assertRaises(UserError), self.cr.savepoint():
            group.unlink()

    def test_caliber_measure_weight_and_original_group(self):
        species = self.species()
        group = self.env['step.management.caliber.group'].create({'code': 'QA249-G', 'name': 'QA249 Jumbo'})
        caliber = self.env['step.management.fruit.caliber'].create({
            'code': 'QA249-2J', 'name': 'QA249 2J', 'group_id': group.id})
        original = (caliber.id, caliber.group_id, caliber.company_id, caliber.company_ids)
        caliber.write({'species_ids': [Command.set(species.ids)],
                       'measure_range': '22–23,9 mm', 'weight_grams': 8.125})
        self.assertEqual((caliber.id, caliber.group_id, caliber.company_id, caliber.company_ids), original)
        self.assertEqual(caliber.species_ids, species)
        self.assertEqual(caliber.measure_range, '22–23,9 mm')
        self.assertEqual(caliber.weight_grams, 8.125)
        for value in [-1, float('inf')]:
            with self.assertRaises(ValidationError), self.cr.savepoint():
                caliber.write({'weight_grams': value})
        caliber.weight_grams = 0
        # All four applications retain their existing relational master.
        relations = [(m, f.name) for m in self.env.registry for f in self.env[m]._fields.values()
                     if f.type == 'many2one' and f.comodel_name == caliber._name]
        self.assertTrue(any(m == 'stock.quant.package' for m, _ in relations))
        self.assertTrue(any(m.startswith('step.export.') for m, _ in relations))
        self.assertEqual(self.env.ref('step_management_costs.action_fruit_caliber').res_model, caliber._name)
        self.assertEqual(self.env['step.management.estimation.curve.line']._fields['caliber_group_id'].comodel_name,
                         group._name)

    def test_color_group_company_and_removal(self):
        second = self.env['res.company'].create({'name': 'QA247 segunda empresa'})
        group = self.env['step.fruit.color.group'].create({'code': 'QA247-S', 'name': 'Compartido',
            'company_ids': [Command.set((self.env.company | second).ids)]})
        color = self.env['step.fruit.color'].create({'code': 'QA247-S', 'name': 'Compartido',
            'company_ids': [Command.set((self.env.company | second).ids)], 'color_group_id': group.id})
        with self.assertRaises(ValidationError), self.cr.savepoint():
            group.company_ids = self.env.company
        narrow = self.env['step.fruit.color.group'].create({'code': 'QA247-N', 'name': 'Local'})
        with self.assertRaises(ValidationError), self.cr.savepoint():
            color.color_group_id = narrow

    def test_group_permissions_and_isolation(self):
        reader = new_test_user(self.env, login='qa247_reader', groups='base.group_user',
                               company_id=self.env.company.id, company_ids=[Command.set(self.env.company.ids)])
        group = self.env['step.fruit.color.group'].create({'code': 'QA247-R', 'name': 'Visible'})
        self.assertEqual(group.with_user(reader).read(['name'])[0]['name'], 'Visible')
        with self.assertRaises(AccessError), self.cr.savepoint():
            self.env['step.fruit.color.group'].with_user(reader).create({'code': 'QA247-X', 'name': 'Prohibido'})
        foreign = self.env['res.company'].create({'name': 'QA247 ajena'})
        hidden = self.env['step.fruit.color.group'].with_company(foreign).create({'code': 'QA247-H', 'name': 'Oculto'})
        self.assertFalse(self.env['step.fruit.color.group'].with_user(reader).search([('id', '=', hidden.id)]))
        with self.assertRaises(AccessError), self.cr.savepoint():
            hidden.with_user(reader).read(['name'])

    def test_effective_forms_and_menu(self):
        for model, fields in [('step.fruit.color', ['species_ids', 'color_group_id']),
                               ('step.management.fruit.caliber', ['species_ids', 'measure_range', 'weight_grams'])]:
            for view_type in ['list', 'form']:
                arch = etree.fromstring(self.env[model].get_view(view_type=view_type)['arch'])
                for field in fields:
                    self.assertTrue(arch.xpath('//field[@name="%s"]' % field))
        for name in ['packing_color_groups', 'export_color_groups']:
            menu = self.env.ref('step_packing_fruit_masters.' + name)
            self.assertEqual(menu.action.res_model, 'step.fruit.color.group')

    def test_manager_edits_native_masters_without_sudo(self):
        editor = new_test_user(self.env, login='qa247_editor',
            groups='stock.group_stock_manager,step_management_costs.group_management_manager',
            company_id=self.env.company.id, company_ids=[Command.set(self.env.company.ids)])
        business = self.env(user=editor, su=False)
        self.assertFalse(business.su)
        species = self.species()
        group = business['step.fruit.color.group'].create({'code': 'QA247-E', 'name': 'Dark'})
        color = business['step.fruit.color'].create({'code': 'QA247-E', 'name': 'Editable',
            'species_ids': [Command.set(species.ids)], 'color_group_id': group.id})
        color.write({'name': 'Editado'})
        caliber_group = business['step.management.caliber.group'].create({'code': 'QA249-E', 'name': 'Jumbo'})
        caliber = business['step.management.fruit.caliber'].create({'code': 'QA249-E', 'name': 'Editable',
            'group_id': caliber_group.id, 'species_ids': [Command.set(species.ids)],
            'measure_range': '22–23,9 mm', 'weight_grams': 8.125})
        caliber.write({'weight_grams': 9.5})
        self.assertEqual(caliber.weight_grams, 9.5)
        self.assertEqual(color.name, 'Editado')
        for model in ['step.fruit.color', 'step.management.fruit.caliber']:
            for kind in ['list', 'form']:
                arch = etree.fromstring(business[model].get_view(view_type=kind)['arch'])
                self.assertTrue(arch.xpath('//field[@name="species_ids"]'))

    def test_t248_existing_group_is_versioned_and_functional(self):
        # The current Packing group is already a code model, not a Studio table.
        model = self.env['ir.model'].search([('model', '=', 'step.packing.caliber.group')])
        self.assertEqual(model.state, 'base')
        species = self.species()[:1]
        group = self.env['step.packing.caliber.group'].create({
            'name': 'QA248 grupo', 'species_id': species.id,
            'caliber_range': '22–23,9 mm', 'weight_range': '8–10'})
        group.write({'name': 'QA248 grupo editado'})
        self.assertEqual(group.species_id, species)
        self.assertEqual(group.caliber_range, '22–23,9 mm')
        menu = self.env.ref('step_packing_operations.menu_packing_config_caliber_group')
        self.assertEqual(menu.action.res_model, group._name)
        self.assertTrue(self.env[group._name].get_view(view_type='form')['arch'])
