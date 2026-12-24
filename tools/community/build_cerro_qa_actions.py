"""Build a fresh private QA overlay. Never touch an installed add-on or database."""
import argparse
import ast
import hashlib
import json
from pathlib import Path
import shutil
import tempfile
from xml.etree import ElementTree as ET

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SOURCE = HERE / 'cerro_qa_actions'
ADDON = 'step_cerro_qa_actions'
FLOW = 'step_cerro_receipt_flow'


def once(source, before, after):
    if source.count(before) != 1:
        raise ValueError('Unexpected source: ' + before[:90])
    return source.replace(before, after)


def section(text, start, end):
    return text[text.index(start):text.index(end, text.index(start) + 1)]


def adapt_stock(src):
    text = src('step_packing_reception_revision/models/product_correction.py')
    imports = text[:text.index('_CORRECTION = object()')]
    imports = once(imports, 'step_inventory_packing.models.fruit_package', FLOW + '.tag')
    imports += ('from odoo.addons.step_cerro_receipt_flow.correction import _CORRECTION, _internal\n'
                'from odoo.addons.step_cerro_receipt_flow.permissions import _scoped\n'
                'from .common import guard\nfrom .trace import require_unused\n\n')
    # Do not register the audit fields or their write guards twice. Reuse the
    # exact private identities from the already deployed Community providers.
    text = (imports + section(text, 'class FruitPackageLine(', 'class ReceiptLine(')
            + "class Picking(models.Model):\n    _inherit = 'stock.picking'\n\n"
            + section(text, '    def _step_check_product_correction', '    def action_step_view_product_corrections')
            + text[text.index('class CorrectProduct('):])
    text = once(text, '        self._check_open_ot()',
                '        if self.package_id.step_packing_production_id:\n'
                "            raise UserError(_('La tarja ya se incorporó a una OT.'))")
    text = once(text, '        self.ensure_one()\n        self.check_access(\'write\')\n        if not self.env.user',
                "        guard(self, True, 'stock.group_stock_manager')\n        if not self.env.user")
    text = once(text, section(text, '    def _check_unused', '    def _plan_line'),
                '    def _check_unused(self, tags):\n        require_unused(self, tags)\n\n')
    text = once(text, '        self.line_ids.check_access', '        self = _scoped(self)\n        self.line_ids.check_access')
    text = once(text, 'class CorrectProduct(models.TransientModel):',
                'class CorrectProduct(models.TransientModel):\n    _allow_sudo_commands = False')
    return text


def adapt_return(src):
    text = src('step_packing_reception_revision/models/receipt_reversal.py')
    text = (text[:text.index('_REVERSE = object()')]
            + 'from odoo.addons.step_cerro_receipt_flow.reversal import _REVERSE\n'
            + 'from odoo.addons.step_cerro_receipt_flow.permissions import _scoped\n'
            + "from .common import guard\n\n\nclass Picking(models.Model):\n    _inherit = 'stock.picking'\n\n"
            + text[text.index('    def _check_fruit_reversal'):])
    text = once(text, "        self.check_access('write')\n        if not self.env.user",
                "        guard(self, True, 'stock.group_stock_manager')\n        if not self.env.user")
    text = once(text, 'picking = self.picking_id.with_context(clean_context(self.env.context), _step_fruit_reverse=_REVERSE)',
                'picking = _scoped(self.picking_id.with_context(clean_context(self.env.context), _step_fruit_reverse=_REVERSE))')
    return text


def adapt_payments(src):
    text = src('step_treasury_invoice_payment/models/payment.py')
    text = once(text, 'import math', 'import math\nfrom .common import guard')
    text = once(text, '    def action_step_select_invoices(self):',
                "    def action_step_select_invoices(self):\n        guard(self, True, 'account.group_account_invoice')")
    text = once(text, "        payment = self.payment_id\n        payment.check_access('write')",
                "        self.check_access('write')\n        payment = self.payment_id\n        guard(payment, True, 'account.group_account_invoice')")
    return once(text, "adjustments = payment.move_id.line_ids.filtered('is_operational_exchange_adjustment')",
                "adjustments = (payment.move_id.line_ids.filtered('is_operational_exchange_adjustment')\n"
                "                        if 'is_operational_exchange_adjustment' in payment.move_id.line_ids._fields\n"
                "                        else self.env['account.move.line'])")


def adapt_payroll(src):
    text = src('step_payroll_engine_transition/models.py')
    text = (text[:text.index('class LegacySnapshot')] + 'from .common import guard\n\n\n'
            + section(text, 'class Contract(', 'class Payslip('))
    return once(text, '    def action_confirm_payroll_migration(self):',
                "    def action_confirm_payroll_migration(self):\n        guard(self, True, 'payroll.group_payroll_manager')")


def adapt_permissions(original):
    # Keep the original interplant refusal, access checks, receipt scope and
    # stock validation. When the new provider is absent, fail closed as before.
    return once(original, "        if self.env.cr.fetchone()[0]:\n            raise UserError(_('Se requiere el proveedor operativo",
                "        if self.env.cr.fetchone()[0] and not fruit._cerro_accepts_checked_quality():\n"
                "            raise UserError(_('Se requiere el proveedor operativo").replace(
        "    def action_step_container_return(self):",
        "    def _cerro_accepts_checked_quality(self):\n"
        "        provider = getattr(self, '_cerro_checked_quality', None)\n"
        "        return bool(provider and provider())\n\n    def action_step_container_return(self):", 1)


def build(output, runtime=None, root=ROOT):
    output = Path(output).resolve()
    if output.exists() or output.is_relative_to(root.resolve()):
        raise ValueError('Choose an unused directory outside the checkout')
    sources = {}

    def src(name):
        text = (root / name).read_text(encoding='utf-8')
        sources[name] = hashlib.sha256(text.encode()).hexdigest()
        return text

    payload = {p.name: p.read_text(encoding='utf-8') for p in SOURCE.iterdir()
               if p.is_file() and p.suffix in ('.py', '.xml', '.csv')}
    payload.update({'correction.py': adapt_stock(src), 'reversal.py': adapt_return(src),
                    'payment.py': adapt_payments(src), 'payroll.py': adapt_payroll(src)})
    payment = 'step_treasury_invoice_payment/'
    payload['payment.xml'] = src(payment + 'views/payment.xml')
    payload['allocation.xml'] = src(payment + 'security/rules.xml')
    payload['ir.model.access.csv'] = (src(payment + 'security/ir.model.access.csv').rstrip() + '\n'
                                      + payload.pop('wizard.csv'))
    for xml, name in [('product_correction', 'correction'), ('receipt_reversal', 'reversal')]:
        arch = ET.fromstring(src('step_packing_reception_revision/views/' + xml + '.xml'))
        # Only bring back the wizards. New picking buttons are scoped to the QA view.
        for record in list(arch):
            if record.find("field[@name='inherit_id']") is not None:
                arch.remove(record)
        payload[name + '.xml'] = ET.tostring(arch, encoding='unicode') + '\n'
    for name, text in payload.items():
        if name.endswith('.py'):
            compile(text, name, 'exec')
        if name.endswith('.xml'):
            ET.fromstring(text)
    if not set(ast.literal_eval(payload['__manifest__.py'])['data']) <= set(payload):
        raise ValueError('Incomplete QA module')
    original = src('tools/community/cerro_receipt_parts/permissions.py')
    permissions = adapt_permissions(original)
    compile(permissions, 'permissions.py', 'exec')
    if runtime:
        flow = Path(runtime).resolve() / FLOW
        if (flow / 'permissions.py').read_text(encoding='utf-8') != original:
            raise ValueError('Receipt provider diverged; do not replace it')
        if any(p.is_symlink() for p in (flow, *flow.rglob('*'))):
            raise ValueError('Expected a private, self-contained copy of the receipt provider')
        for name, token in [('correction', '_CORRECTION'), ('reversal', '_REVERSE'), ('tag', 'StepFruitPackageLine')]:
            if token not in (flow / (name + '.py')).read_text(encoding='utf-8'):
                raise ValueError('Missing receipt binding: ' + name)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        stage = Path(tmp) / 'overlay'
        module = stage / ADDON
        module.mkdir(parents=True)
        for name, text in payload.items():
            (module / name).write_bytes(text.encode())
        if runtime:
            shutil.copytree(flow, stage / FLOW, ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
            (stage / FLOW / 'permissions.py').write_bytes(permissions.encode())
        else:
            (stage / 'permissions.py.preview').write_bytes(permissions.encode())
        manifest = {'runtime_included': bool(runtime), 'sources': sources, 'sha256': {
            path.relative_to(stage).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in sorted(stage.rglob('*')) if path.is_file()}}
        (stage / 'qa-package.json').write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding='utf-8')
        stage.rename(output)
    return manifest


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--runtime', type=Path, help='Private copy of the active addons directory')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    result = build(args.output, args.runtime)
    print('QA overlay' if result['runtime_included'] else 'Offline preview only', len(result['sha256']))
