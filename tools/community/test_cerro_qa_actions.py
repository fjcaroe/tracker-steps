"""Offline regression tests. Run with python tools/community/test_cerro_qa_actions.py."""
import ast
import csv
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from xml.etree import ElementTree as ET

from build_cerro_qa_actions import ADDON, FLOW, HERE, SOURCE, build
from probe_cerro_qa_actions import buttons, ORIGINS

spec = importlib.util.spec_from_file_location('cerro_policy', SOURCE / 'policy.py')
policy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(policy)


class PolicyTests(unittest.TestCase):
    def test_environment_boundary(self):
        self.assertTrue(policy.isolated('qa_community', 'true', ''))
        self.assertTrue(policy.isolated('qa_community_rehearsal', 'true', ''))
        for db in ('main', 'production', 'dev', 'qa_community_extra', None):
            self.assertFalse(policy.isolated(db, 'true', ''))
        for option in ('false', '1', True, None):
            self.assertFalse(policy.isolated('qa_community', option, ''))
        self.assertFalse(policy.isolated('qa_community', 'true', 'localhost'))

    def test_dispatch_sequence_and_integrity(self):
        rows = [(4, 120, 1, 12.3, 2), (5, 121, 1, 2, False)]
        proof = policy.fingerprint([4, 1], rows)
        self.assertEqual(proof, policy.fingerprint([4, 1], rows[::-1]))
        for event, state, expected in [('create', False, 'draft'), ('confirm', 'draft', 'confirmed'),
                                       ('reopen', 'confirmed', 'draft'), ('submit', 'confirmed', 'queued'),
                                       ('verify', 'queued', 'checked')]:
            self.assertEqual(expected, policy.transition(event, state, proof, proof))
        for changed in [policy.fingerprint([4, 2], rows), policy.fingerprint([4, 1], rows[:1]),
                        policy.fingerprint([4, 1], [(4, 120, 1, 13.1, 2), rows[1]])]:
            for event, state in [('verify', 'queued'), ('submit', 'confirmed')]:
                with self.assertRaises(ValueError):
                    policy.transition(event, state, proof, changed)

    def test_replays_and_out_of_order_events(self):
        for event in ('create', 'confirm', 'reopen', 'submit', 'verify', 'invalid'):
            for state in (False, 'draft', 'confirmed', 'queued', 'checked', 'accepted'):
                if (event, state) not in policy.TRANSITIONS:
                    with self.assertRaises(ValueError):
                        policy.transition(event, state, 'proof', 'proof')

    def test_invalid_quantities(self):
        for rows in [[], *[[(1, 1, 1, q, 1)] for q in (0, -1, float('inf'), float('nan'))]]:
            with self.assertRaises(ValueError):
                policy.fingerprint([], rows)

    def test_quality(self):
        self.assertTrue(policy.quality_complete([1, 2], [(2, 'pass'), (1, 'pass')]))
        self.assertTrue(policy.quality_complete([], [(None, 'pass')]))
        for rows in ([], [(1, 'pass')], [(1, 'pass'), (2, 'fail')], [(1, 'none'), (2, 'pass')],
                     [(1, 'pass'), (2, 'pass'), (None, 'fail')]):
            self.assertFalse(policy.quality_complete([1, 2], rows))

    def test_inventory_ignores_child_buttons(self):
        self.assertEqual(buttons('<form><button type="object" name="a"/><field name="items">'
                                 '<list><button type="object" name="b"/></list></field></form>'), {'a'})


class PackageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name)
        self.out = self.folder / 'one'
        self.module = self.out / ADDON
        self.proof = build(self.out)

    def test_reproducible_and_non_destructive(self):
        self.assertEqual(self.proof, build(self.folder / 'two'))
        self.assertFalse(self.proof['runtime_included'])
        with self.assertRaises(ValueError):
            build(self.out)
        flow = self.folder / FLOW
        flow.mkdir()
        (flow / 'permissions.py').write_text('different')
        with self.assertRaises(ValueError):
            build(self.folder / 'third', self.folder)
        self.assertFalse((self.folder / 'third').exists())

    def test_complete_package(self):
        flow = self.folder / FLOW
        flow.mkdir()
        (flow / 'permissions.py').write_bytes((HERE / 'cerro_receipt_parts/permissions.py').read_bytes())
        for file, token in [('tag', 'StepFruitPackageLine'), ('correction', '_CORRECTION'), ('reversal', '_REVERSE')]:
            (flow / (file + '.py')).write_text(token)
        out = self.folder / 'package'
        self.assertTrue(build(out, self.folder)['runtime_included'])
        source = (out / FLOW / 'permissions.py').read_text(encoding='utf-8')
        self.assertIn('and not fruit._cerro_accepts_checked_quality()', source)
        self.assertIn('step_interplant_guide_id IS NOT NULL', source)
        self.assertNotIn('_cerro_accepts_checked_quality', (flow / 'permissions.py').read_text(encoding='utf-8'))

    def test_methods_and_views(self):
        declared, exposed = set(), set()
        for path in self.module.glob('*.py'):
            for cls in ast.parse(path.read_text(encoding='utf-8')).body:
                if not isinstance(cls, ast.ClassDef):
                    continue
                names = [n.value.value for n in cls.body if isinstance(n, ast.Assign)
                         and n.targets[0].id in ('_name', '_inherit') and isinstance(n.value, ast.Constant)]
                if names:
                    declared.update((names[0], n.name) for n in cls.body if isinstance(n, ast.FunctionDef))
        for path in self.module.glob('*.xml'):
            for record in ET.parse(path).findall("./record[@model='ir.ui.view']"):
                model = record.find("field[@name='model']").text
                for button in record.findall(".//button[@type='object']"):
                    exposed.add((model, button.get('name')))
        self.assertEqual(sum(map(len, policy.CANDIDATES.values())), 18)
        self.assertEqual(policy.OTHERS, {
            'account.move': ('action_view_documents_account_move', 'l10n_cl_button_yield_entry', 'l10n_cl_yield_invoice'),
            'res.partner': ('action_step_container_location',),
            'hr.contract': ('action_request_expiry',),
        })
        self.assertEqual(policy.compare_actions(policy.CANDIDATES, declared), [])
        # The two original expiry buttons share one method. They are checked
        # against the compiled contract form by the online probe.
        self.assertEqual(ORIGINS['hr.contract'], ('step_payroll_contract_cause.view_contract_expiry_button',))
        self.assertEqual(policy.compare_actions(policy.CANDIDATES, exposed),
                         [('hr.contract', 'action_request_expiry')])
        self.assertIn(('step.hr.contract.expiry', 'action_confirm'), declared)
        self.assertIsNone(ET.parse(self.module / 'report.xml').find('.//td[@t-field]'))
        self.assertFalse(exposed - declared)
        self.assertIn(('step.reception.product.correction', 'action_apply'), declared)
        self.assertIn(('step.fruit.receipt.reversal', 'action_apply'), declared)

    def test_boundaries(self):
        body = (self.module / 'dispatch.py').read_text(encoding='utf-8')
        for name in ('requests', 'urllib', 'socket', 'subprocess', '.sudo(', 'ir.sequence', "'l10n_cl_dte_status':"):
            self.assertNotIn(name, body)
        for name in ('correction', 'reversal'):
            content = (self.module / (name + '.py')).read_text(encoding='utf-8')
            self.assertIn('step_cerro_receipt_flow.', content)
            self.assertNotIn('step_inventory_packing.', content)
            self.assertIn('_scoped(', content)
            self.assertIn('stock.group_stock_manager', content)
        with (self.module / 'ir.model.access.csv').open(encoding='utf-8') as data:
            entries = list(csv.DictReader(data))
        self.assertEqual(len(entries), 4)
        self.assertTrue(all(row['group_id:id'] for row in entries))
        self.assertEqual(json.loads((self.out / 'qa-package.json').read_text()), self.proof)


if __name__ == '__main__':
    unittest.main(verbosity=2)
