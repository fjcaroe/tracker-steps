from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestContractCommunes(TransactionCase):
    def test_new_contract_resolves_native_chilean_communes(self):
        model = self.env["hr.contract"]
        city = self.env["res.city"].search([
            ("country_id.code", "=", "CL"), ("code", "!=", False),
        ], limit=1)
        self.assertTrue(city)
        for field in ("commune_signature_id", "work_commune_id"):
            self.assertEqual(model._fields[field].comodel_name, "res.city")
        spec = {
            "commune_signature_id": {"fields": {"display_name": {}}},
            "work_commune_id": {"fields": {"display_name": {}}},
            "work_region_id": {"fields": {"display_name": {}}},
            "employee_id": {"fields": {"display_name": {}}},
            "name": {}, "wage": {}, "date_start": {},
        }
        model.onchange({}, [], spec)
        employee = self.env["hr.employee"].with_context(tracking_disable=True).create({
            "name": "Private contract commune fixture",
        })
        contract = model.with_context(tracking_disable=True).create({
            "name": "Private contract commune fixture",
            "employee_id": employee.id, "wage": 750000,
            "commune_signature_id": city.id,
            "work_commune_id": city.id,
            "work_region_id": city.state_id.id,
        })
        data = contract.web_read(spec)[0]
        self.assertEqual(data["work_commune_id"]["id"], city.id)
        self.assertEqual(data["commune_signature_id"]["id"], city.id)
