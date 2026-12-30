"""Rehearse or apply only the reported, still-open payroll receipts in SyS."""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import pwd
import subprocess

from move_ecoplantas_to_development import odoo


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('rehearse', 'apply'))
    parser.add_argument('plan', type=Path)
    parser.add_argument('evidence', type=Path)
    parser.add_argument('--copy', help='Fresh certified SyS copy; mandatory for rehearsal')
    parser.add_argument('--overlay', type=Path, help='Certified copy addons')
    parser.add_argument('--backup', type=Path, help='Decoded deployment backup; mandatory for apply')
    args = parser.parse_args()
    assert os.geteuid() == 0
    target = json.loads(Path(__file__).with_name('environments.json').read_text())['environments']['sys']
    plan = json.loads(args.plan.read_text())
    assert plan and all(set(case) == {'payslip_id', 'company_id', 'expected_days'} for case in plan)
    assert all(type(case['payslip_id']) is int and type(case['company_id']) is int
               and case['expected_days'] in (0, 30) for case in plan)
    fingerprint = hashlib.sha256(args.plan.read_bytes()).hexdigest()
    assert (args.action == 'rehearse') == bool(args.copy)
    assert not args.copy or args.copy.startswith('MANAGEMENT_QA_SYS_')
    database = args.copy or target['database']
    args.evidence.mkdir(parents=True, exist_ok=True, mode=0o750)
    user = subprocess.check_output(['systemctl', 'show', '-p', 'User', '--value', target['service']], text=True).strip()
    os.chown(args.evidence, 0, pwd.getpwnam(user).pw_gid)
    proof = args.evidence / 'rehearsal.json'
    if args.action == 'apply':
        assert args.backup and (args.backup / 'database.dump').is_file()
        subprocess.run(['pg_restore', '--file=/dev/null', str(args.backup / 'database.dump')], check=True)
        assert json.loads(proof.read_text())['plan_sha256'] == fingerprint
    script = '''
import json
from odoo import api
module = env['ir.module.module'].search([('name','=','step_payroll_attendance_refresh')])
assert module.state == 'installed' and module.latest_version == '18.0.1.0.0'
env.cr.execute('SELECT id FROM hr_payslip WHERE id=ANY(%s) ORDER BY id FOR UPDATE',
               ([case['payslip_id'] for case in PLAN],))
assert len(env.cr.fetchall()) == len(PLAN)
users = env['res.users'].search([('active','=',True),('share','=',False),('id','!=',1)]).filtered(
    lambda u:u.has_group('hr_payroll.group_hr_payroll_manager'))
result = []
for case in PLAN:
    manager = users.filtered(lambda u:case['company_id'] in u.company_ids.ids)[:1]
    assert manager
    scoped = api.Environment(env.cr, manager.id, dict(env.context,allowed_company_ids=[case['company_id']]),su=False)
    slip = scoped['hr.payslip'].browse(case['payslip_id']).exists()
    slip.invalidate_recordset()
    assert slip.company_id.id == case['company_id'] and slip.state in ('draft','verify')
    assert str(slip.date_from) == '2026-12-01' and str(slip.date_to) == '2026-12-31'
    assert not slip.move_id
    original = slip.input_line_ids.read(['input_type_id','name','amount'])
    slip.compute_sheet()
    work = slip.worked_days_line_ids.filtered(lambda l:l.work_entry_type_id.code == 'WORK100')
    assert sum(work.mapped('number_of_days')) == case['expected_days']
    assert slip.input_line_ids.read(['input_type_id','name','amount']) == original
    net = sum(slip.line_ids.filtered(lambda l:l.code == 'NET').mapped('total'))
    basic = sum(slip.line_ids.filtered(lambda l:l.code == 'BASIC').mapped('total'))
    if case['expected_days'] == 0:
        assert not basic and not net, 'The reported full-day absence must leave zero payable salary'
    result.append(dict(payslip_id=slip.id,days=sum(work.mapped('number_of_days')),basic=basic,net=net))
env.flush_all()
if APPLY:
    env.cr.commit()
else:
    env.cr.rollback()
print('REPORTED_PAYROLL_RECALCULATED ' + json.dumps(result))
'''
    script = 'PLAN=' + repr(plan) + '\nAPPLY=' + repr(args.action == 'apply') + '\n' + script
    options = ()
    if args.overlay:
        import configparser
        cfg = configparser.ConfigParser(interpolation=None)
        cfg.read(target['config'])
        options = ('--addons-path=' + str(args.overlay) + ',' + cfg['options']['addons_path'],)
    with open('/run/lock/steps-environments.lock', 'a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        result = odoo(target['config'], database, user, Path('/opt/odoo18/odoo-bin'),
                      args.evidence / (args.action + '.log'), script, args=options)
        row = next(line.split('REPORTED_PAYROLL_RECALCULATED ', 1)[1] for line in result.splitlines()
                   if line.startswith('REPORTED_PAYROLL_RECALCULATED '))
        document = {'plan_sha256': fingerprint, 'database': database, 'applied': args.action == 'apply',
                    'receipts': json.loads(row)}
        (args.evidence / ('applied.json' if args.action == 'apply' else 'rehearsal.json')).write_text(json.dumps(document))
        print('REPORTED_PAYROLL_OK', json.dumps(document))


if __name__ == '__main__':
    main()
