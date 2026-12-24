"""Pure rules shared by the QA add-on and its offline tests."""
from decimal import Decimal
import hashlib
import json

# The final five mappings are hypotheses until compared against the live QA inventory.
PICKING = (
    'action_create_dispatch_guide', 'create_delivery_guide', 'print_delivery_guide_pdf',
    'l10n_cl_set_delivery_guide_to_draft', 'l10n_cl_confirm_draft_delivery_guide',
    'l10n_cl_send_dte_to_sii', 'l10n_cl_verify_dte_status',
    'check_quality', 'button_quality_alert', 'open_quality_alert_picking',
    'action_open_quality_check_picking', 'action_step_correct_c_product',
    'action_step_reverse_fruit_receipt',
)
OTHERS = {
    'account.move': ('action_view_dispatch_guides', 'action_fruit_review_proforma'),
    'account.payment': ('action_step_select_invoices',),
    'hr.contract': ('action_view_documents', 'action_confirm_payroll_migration'),
}
CANDIDATES = {'stock.picking': PICKING, **OTHERS}

# These are local exercise states. Never put them into l10n_cl_dte_status.
TRANSITIONS = {
    ('create', False): 'draft',
    ('confirm', 'draft'): 'confirmed',
    ('reopen', 'confirmed'): 'draft',
    ('submit', 'confirmed'): 'queued',
    ('verify', 'queued'): 'checked',
}


def isolated(database, neutralized, listen_addresses):
    return database in ('qa_community', 'qa_community_rehearsal') and (
        neutralized == 'true' and listen_addresses == '')


def fingerprint(header, lines):
    if not lines:
        raise ValueError('empty')
    normalized = []
    for key, product, unit, quantity, lot in lines:
        amount = Decimal(str(quantity))
        if not amount.is_finite() or amount <= 0:
            raise ValueError('quantity')
        normalized.append((key, product, unit, str(amount.normalize()), lot))
    payload = json.dumps([header, sorted(normalized)], separators=(',', ':'), allow_nan=False)
    return hashlib.sha256(payload.encode()).hexdigest()


def transition(event, state, previous, current):
    target = TRANSITIONS.get((event, state))
    if not target or not current:
        raise ValueError('state')
    if event not in ('create', 'confirm', 'reopen') and current != previous:
        raise ValueError('changed')
    return target


def quality_complete(required, results):
    """Refuse missing, pending or failed inspections, including manual ones."""
    return bool(results) and all(state == 'pass' for _, state in results) and (
        set(required) <= {point for point, _ in results if point})


def compare_actions(expected, available):
    return sorted({(model, name) for model, names in expected.items()
                   for name in names} - set(available))
