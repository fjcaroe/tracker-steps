from datetime import date

from odoo.exceptions import ValidationError
from odoo.tests import TransactionCase, tagged
from odoo.tools.safe_eval import safe_eval


@tagged("post_install", "-at_install")
class TestPayrollPersonalTime(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        company = cls.env.company
        cls.current, cls.previous, cls.future = cls.env["hr.employee"].create([
            {"name": "T252 employee", "company_id": company.id},
            {"name": "T252 employee", "company_id": company.id},
            {"name": "T252 employee", "company_id": company.id},
        ])
        cls.env["hr.contract"].create([
            {"name": "Current", "employee_id": cls.current.id, "wage": 600000,
             "date_start": date(2026, 11, 2), "date_end": date(2026, 11, 30), "state": "open"},
            {"name": "Previous", "employee_id": cls.previous.id, "wage": 600000,
             "date_start": date(2026, 11, 3), "date_end": date(2026, 11, 27), "state": "close"},
            {"name": "Future", "employee_id": cls.future.id, "wage": 600000,
             "date_start": date(2026, 12, 1), "state": "draft"},
        ])
        cls.leave_type = cls.env["hr.leave.type"].create({
            "name": "T252 personal time", "requires_allocation": "no", "leave_validation_type": "hr",
        })
        cls.day = date(2026, 11, 30)
        cls.model = cls.env["hr.leave"].with_context(step_payroll_require_active_contract=True)

    def values(self, employee, end=None):
        return {
            "employee_id": employee.id,
            "holiday_status_id": self.leave_type.id,
            "request_date_from": self.day,
            "request_date_to": end or self.day,
        }

    def test_valid_personal_time_uses_native_employee(self):
        request = self.model.create(self.values(self.current))
        self.assertEqual(request.employee_id, self.current)
        self.assertEqual(request.request_date_from, self.day)
        with self.assertRaises(ValidationError), self.env.cr.savepoint():
            request.request_date_to = date(2026, 12, 1)
        self.assertEqual(request.request_date_to, self.day)

    def test_ineligible_contracts_and_scope(self):
        for employee in self.previous | self.future:
            with self.assertRaises(ValidationError), self.env.cr.savepoint():
                self.model.create(self.values(employee))
        outside = self.env["hr.leave"].create(self.values(self.previous))
        self.assertEqual(outside.employee_id, self.previous)

    def test_form_domain_lists_only_employees_with_eligible_contracts(self):
        from lxml import etree

        view = self.model.get_view(self.env.ref("hr_holidays.hr_leave_view_form_manager").id, "form")
        tree = etree.fromstring(view["arch"].encode())
        widget = tree.xpath("//field[@name='employee_id'][@widget='many2one_avatar_user']")[0]
        action = self.env.ref("hr_payroll_holidays.hr_leave_work_entry_action")
        context = safe_eval(action.context)
        self.assertTrue(context["step_payroll_require_active_contract"])
        scope = {"context": context, "request_date_from": self.day, "request_date_to": self.day, "today": self.day}
        domain = safe_eval(widget.get("domain"), scope)
        domain += [("id", "in", (self.current | self.previous | self.future).ids)]
        self.assertEqual(self.env["hr.employee"].search(domain), self.current)
