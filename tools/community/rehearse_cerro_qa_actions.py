"""Odoo shell tests on a disposable copy. Never run against the QA used for training."""
import json


def exercise(env):
    from odoo.addons.step_cerro_qa_actions.common import ensure_qa
    from odoo.exceptions import UserError, AccessError

    if env.cr.dbname != 'qa_community_rehearsal':
        raise RuntimeError('A disposable rehearsal database is required')
    ensure_qa(env)
    passed = set()
    errors = set()
    users = env['res.users'].search([('share', '=', False), ('active', '=', True), ('id', '!=', 1)])
    fiscal = ('l10n_cl_dte_file', 'l10n_cl_sii_send_file', 'l10n_cl_sii_send_ident',
              'l10n_cl_draft_status', 'l10n_latam_document_type_id')

    def verify(condition, label):
        if not condition:
            raise AssertionError(label)

    def dispatch(record):
        before = record.read(list(fiscal), load=None)
        record.create_delivery_guide()
        record.l10n_cl_confirm_draft_delivery_guide()
        record.l10n_cl_set_delivery_guide_to_draft()
        record.l10n_cl_confirm_draft_delivery_guide()
        record.l10n_cl_send_dte_to_sii()
        record.l10n_cl_verify_dte_status()
        verify(record.cerro_qa_state == 'checked', 'dispatch state')
        verify(record.print_delivery_guide_pdf()['type'] == 'ir.actions.report', 'report')
        verify(record.read(list(fiscal), load=None) == before, 'fiscal fields changed')
        try:
            record.write({'cerro_qa_state': 'draft'})
        except AccessError:
            return
        raise AssertionError('Direct state modification succeeded')

    def receipts(record):
        for method, model in [('action_step_correct_c_product', 'step.reception.product.correction'),
                              ('action_step_reverse_fruit_receipt', 'step.fruit.receipt.reversal')]:
            action = getattr(record, method)()
            verify(action['res_model'] == model and action['context']['default_picking_id'] == record.id, method)
            record.env[model].get_views([(False, 'form')])

    def inspect(record):
        action = record.check_quality()
        wizard = record.env[action['res_model']].with_context(**action['context']).create({
            'picking_id': record.id, 'result': 'fail', 'note': 'Ensayo reversible de rechazo'})
        wizard.action_apply()
        verify(not record._cerro_checked_quality(), 'Failed inspection accepted')
        verify(record.action_open_quality_check_picking()['res_model'] == 'quality.check', 'checks')
        record.button_quality_alert()
        count = len(record.quality_alert_ids)
        record.button_quality_alert()
        verify(count and len(record.quality_alert_ids) == count, 'Duplicate or missing alert')
        verify(record.open_quality_alert_picking()['res_model'] == 'quality.alert', 'alerts')

    def approved(record):
        action = record.check_quality()
        wizard = record.env[action['res_model']].with_context(**action['context']).create({
            'picking_id': record.id, 'result': 'pass'})
        wizard.action_apply()
        verify(record._cerro_checked_quality(), 'Approved inspection not accepted')

    def internal(record):
        actor = record.env
        actor.cr.execute("""SELECT id FROM res_partner WHERE active AND step_carga
            AND (company_id IS NULL OR company_id=%s) ORDER BY id LIMIT 1""", [actor.company.id])
        row = actor.cr.fetchone()
        if not row:
            raise UserError('No carrier')
        action = record.action_create_dispatch_guide()
        wizard = actor[action['res_model']].with_context(**action['context']).create({
            'picking_id': record.id, 'carrier_id': row[0], 'truck_plate': 'QA-TEST',
            'origin_address': 'Origen de ensayo', 'destination_address': 'Destino de ensayo'})
        created = wizard.action_apply()
        guide = actor['step.dispatch.guide'].browse(created['res_id'])
        verify(guide.picking_id == record and guide.state == 'draft' and guide.line_ids, 'Draft guide')

    def window(method, expected):
        def check(record):
            action = getattr(record, method)()
            verify(action['res_model'] == expected, method)
            record.env[expected].get_views(action.get('views') or [(False, 'form')])
        return check

    pending = [('state', 'not in', ['cancel', 'done']), ('check_ids', '=', False)]
    tests = {
        'dispatch': ('stock.picking', [('state', '=', 'done'), ('picking_type_code', '=', 'outgoing'),
                                      ('cerro_qa_state', '=', False)], dispatch),
        'internal': ('stock.picking', [('state', '!=', 'cancel'), ('dispatch_guide_ids', '=', False),
                                      ('picking_type_code', 'in', ['internal', 'outgoing'])], internal),
        'receipt_wizards': ('stock.picking', [('state', '=', 'done'), ('step_fruit_reception_kind', '=', 'process'),
                                              ('step_fruit_reversal_id', '=', False)], receipts),
        'quality_rejected': ('stock.picking', pending, inspect),
        'quality_passed': ('stock.picking', pending, approved),
        'billed_guides': ('account.move', [('move_type', '=', 'out_invoice')],
                          window('action_view_dispatch_guides', 'step.dispatch.guide')),
        'proforma_review': ('account.move', [('state', '=', 'draft'), ('move_type', '=', 'in_invoice'),
                                             ('step_fruit_origin_order_ids', '!=', False)],
                            window('action_fruit_review_proforma', 'step.packing.production')),
        'payment': ('account.payment', [('state', '=', 'draft'), ('partner_id', '!=', False)],
                    window('action_step_select_invoices', 'step.treasury.payment.invoice.select')),
        'contract_documents': ('hr.contract', [], window('action_view_documents', 'hr.labor.document')),
        'contract_review': ('hr.contract', [('step_payroll_migration_review', '=', True)],
                            lambda record: record.action_confirm_payroll_migration()),
    }
    try:
        for user in users:
            for company in user.company_ids:
                for name, (model, domain, check) in tests.items():
                    if name in passed:
                        continue
                    obj = env[model].with_user(user).with_context(
                        allowed_company_ids=[company.id], tracking_disable=True, mail_notify_force_send=False)
                    try:
                        with env.cr.savepoint():
                            sample = obj.search([('company_id', '=', company.id)] + domain, limit=5)
                    except AccessError:
                        continue
                    for record in sample:
                        try:
                            with env.cr.savepoint() as point:
                                check(record)
                                if name == 'contract_review':
                                    verify(not record.step_payroll_migration_review, 'contract not confirmed')
                                env.flush_all()
                                point.rollback()
                            passed.add(name)
                            break
                        except (AccessError, UserError) as exc:
                            errors.add((name, type(exc).__name__))
        missing = sorted(set(tests) - passed)
        print('CERRO_QA_REHEARSAL', json.dumps({'passed': sorted(passed), 'missing': missing,
              'denials': sorted(errors)}))
        if missing:
            raise RuntimeError('Insufficient functional evidence for ' + ', '.join(missing))
    finally:
        env.cr.rollback()


if __name__ == '__main__':
    exercise(env)
