from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestErpNavigation(TransactionCase):
    def test_company_profile_selection(self):
        company = self.env.ref("base.main_company")
        for profile in ("agriculture", "greenhouse", "export", False):
            company.steps_erp_profile = profile
            self.assertEqual(company.steps_erp_profile, profile)

    def test_company_profile_form(self):
        view = self.env["res.company"].get_view(view_id=self.env.ref("base.view_company_form").id,
                                                view_type="form")
        self.assertIn('name="steps_erp_profile"', view["arch"])
