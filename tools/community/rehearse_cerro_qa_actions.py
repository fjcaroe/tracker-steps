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
        report = record.env['ir.actions.report']
        pdf, ext = report._render_qweb_pdf('step_cerro_qa_actions.print_guide', res_ids=record.ids)
        verify(ext == 'pdf' and pdf.startswith(b'%PDF'), 'PDF output')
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

    def documents(record):
        action = record.action_view_documents_account_move()
        verify(action['res_model'] == 'ir.attachment', 'attachment action')
        files = record.env['ir.attachment']
        files.get_views(action['views'])
        sample = files.create({'name': 'QA-attachment.txt', 'raw': b'QA', 'res_model': record._name,
                               'res_id': record.id, 'company_id': record.company_id.id})
        linked = files.search(action['domain'])
        verify(sample in linked, 'missing test attachment')
        verify(all(f.res_model == record._name and f.res_id == record.id for f in linked), 'attachment scope')
        if not linked:
            raise UserError('No attached sample')

    def yielding(record):
        actor = record.env
        entry = actor['account.move'].search([('company_id', '=', record.company_id.id), ('move_type', '=', 'entry'),
                                               ('l10n_cl_yielded_invoice_id', '=', False)], limit=1)
        if not entry:
            raise UserError('No entry sample')
        # Fixture only. The UI has no method to make, sign or submit a cession.
        actor.cr.execute('UPDATE account_move SET l10n_cl_yielded_invoice_id=%s WHERE id=%s', [record.id, entry.id])
        entry.invalidate_recordset(['l10n_cl_yielded_invoice_id'])
        record.invalidate_recordset(['l10n_cl_aec_entry_ids'])
        verify(record.l10n_cl_button_yield_entry()['res_id'] == entry.id, 'forward link')
        verify(entry.l10n_cl_yield_invoice()['res_id'] == record.id, 'reverse link')
        try:
            entry.write({'l10n_cl_yielded_invoice_id': False})
        except AccessError:
            return
        raise AssertionError('Mutable cession')

    def containers(record):
        action = record.action_step_container_location()
        location = record.env['stock.location'].browse(action['res_id'])
        verify(location.step_producer_id == record and location.company_id == record.env.company
               and location.usage == 'internal', 'location')
        verify(record.action_step_container_location()['res_id'] == location.id, 'duplicate location')

    def expiry(record):
        action = record.action_request_expiry()
        cause = record.env['step.hr.termination.cause'].search([
            ('active', '=', True), ('company_id', 'in', [False, record.company_id.id])], limit=1)
        if not cause:
            raise UserError('No active cause')
        obj = record.env[action['res_model']].with_context(**action['context'])
        obj.get_views(action['views'])
        wizard = obj.create({'contract_id': record.id, 'cause_id': cause.id})
        wizard.action_confirm()
        verify(record.state == 'close' and record.termination_cause_id == cause, 'expiry')
        try:
            wizard.action_confirm()
        except UserError:
            return
        raise AssertionError('Duplicate expiry')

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
        'documents': ('account.move', [], documents),
        'yield_both_directions': ('account.move', [('move_type', '=', 'out_invoice'),
                                                   ('l10n_cl_aec_entry_ids', '=', False)], yielding),
        'container_location': ('res.partner', [('is_productor', '=', True)], containers),
        'contract_expiry': ('hr.contract', [('state', '=', 'open')], expiry),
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
                            companies = [company.id, False] if model == 'res.partner' else [company.id]
                            sample = obj.search([('company_id', 'in', companies)] + domain, limit=25)
                    except AccessError:
                        continue
                    for record in sample:
                        try:
                            with env.cr.savepoint() as point:
                                check(record)

                                env.flush_all()
                                point.rollback()
                            passed.add(name)
                            print('PASS', name, flush=True)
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


if globals().get('__name__') == '__main__' or 'env' in globals():
    exercise(env)
