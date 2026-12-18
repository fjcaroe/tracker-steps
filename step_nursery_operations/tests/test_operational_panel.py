from datetime import date, datetime
from unittest.mock import patch

from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestNurseryOperationalPanel(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env.company.step_nursery_company = True
        cls.panel = cls.env["step.nursery.operational.panel"].with_context(tz="America/Santiago")

    def test_refresh_shows_material_consumption_and_other_sections(self):
        panel = self.panel.create({"period": "week"})
        with patch("odoo.fields.Date.context_today", return_value=date(2026, 12, 14)):
            action = panel.action_refresh()

        self.assertEqual(action["res_id"], panel.id)
        self.assertEqual((panel.date_from, panel.date_to), (date(2026, 12, 14), date(2026, 12, 20)))
        for section in ("Producción", "Planificación", "Consumo de materia prima", "Costos", "Calidad"):
            self.assertIn(section, panel.panel)

    def test_local_dates_end_at_next_midnight(self):
        panel = self.panel.create({})
        self.assertEqual(panel._utc_bounds(date(2026, 12, 14), date(2026, 12, 14)), (
            datetime(2026, 12, 14, 3), datetime(2026, 12, 15, 3),
        ))

    def test_other_company_cannot_refresh_panel(self):
        other = self.env["res.company"].create({"name": "Otra empresa de prueba"})
        panel = self.panel.create({"company_id": other.id})
        with self.assertRaises(AccessError):
            panel.action_refresh()
