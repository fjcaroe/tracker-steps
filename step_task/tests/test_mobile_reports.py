from odoo import Command
from odoo.tests import HttpCase, tagged


@tagged('post_install', '-at_install')
class TestMobileReports(HttpCase):
    def test_session_uses_the_company_mobile_report_setting(self):
        company = self.env.company
        other = self.env['res.company'].create({'name': 'Task QA con informes'})
        company.step_task_hide_mobile_reports = True
        for login, current, available in (
            ('qa-task-nursery-report', company, False),
            ('qa-task-standard-report', other, True),
        ):
            user = self.env['res.users'].with_context(no_reset_password=True).create({
                'name': login, 'login': login, 'password': login,
                'company_id': current.id, 'company_ids': [Command.set(current.ids)],
                'groups_id': [Command.set(self.env.ref('base.group_user').ids)],
            })
            self.authenticate(login, login)
            response = self.url_open('/api/task/session', timeout=240)
            self.assertEqual(response.status_code, 200)
            payload = response.json()
            self.assertEqual(payload['user']['id'], user.id)
            self.assertEqual(payload['company']['id'], current.id)
            self.assertIs(payload['mobile_reports'], available)
            self.assertIn('no-store', response.headers['Cache-Control'])
