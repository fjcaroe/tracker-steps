from datetime import date
from html import escape
from unittest.mock import Mock, patch

from odoo import fields
from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged

from ..models import previred_indicator


PERIOD = date(2099, 1, 19)


def table(heading, rows):
    body = "".join(
        "<tr>" + "".join(f"<td>{escape(cell)}</td>" for cell in row) + "</tr>"
        for row in rows
    )
    return f"<table><thead><tr><th>{heading}</th></tr></thead><tbody>{body}</tbody></table>"


def publication():
    """Synthetic values in the current official table layout."""
    content = "".join((
        table("VALOR UF", (("Al 31 de Enero del 2099:", "$ 53.100,45"),
                           ("Al 31 de Diciembre del 2098:", "$ 52.999,10"))),
        table("Valor UTM UTA", (("Enero 2099", "$ 81.000", "$ 972.000"),)),
        table("Rentas topes imponibles", (("Para afiliados a una AFP", "$ 4.500.100"),
                                         ("Para afiliados al IPS", "$ 3.200.200"),
                                         ("Para Seguro de Cesantía", "$ 7.100.300"))),
        table("Rentas mínimas imponibles", (("Trab. Dependientes e Independientes", "$ 600.000"),
                                          ("Menores de 18 y Mayores de 65", "$ 500.000"),
                                          ("Trabajadores de Casa Particular", "$ 610.000"),
                                          ("Para fines no remuneracionales", "$ 400.000"))),
        table("Ahorro previsional voluntario", (("Tope Mensual", "$ 2.450.000"),
                                               ("Tope Anual", "$ 25.450.000"))),
        table("Depósito convenido", (("Tope Anual", "$ 35.000.000"),)),
        table("Asignación familiar", (("1 (A)", "$ 23.000", "A"),
                                      ("2 (B)", "$ 14.000", "B"),
                                      ("3 (C)", "$ 4.500", "C"))),
        table("Tasa cotización AFP", [(afp, "11,17%", "0,1%", "11,27%")
                                      for afp in previred_indicator.AFPS]),
        table("Seguro social", (("Rentabilidad Protegida", "0.90%"),
                                ("Expectativa de Vida", "0.73%"),
                                ("Seguro de Invalidez y Sobrevivencia (SIS)", "1,78%"))),
        table("Distribución del 7% salud", (("CCAF", "4,2% R.I."), ("FONASA", "2,8% R.I."))),
        table("Seguro de Cesantía (AFC)", (("Plazo Indefinido", "2,4% R.I.", "0,6% R.I."),
                                          ("Plazo Fijo", "3% R.I.", "–"),
                                          ("Plazo Indefinido 11 años o más", "0,8% R.I.", "–"),
                                          ("Trabajador de Casa Particular", "3% R.I.", "–"))),
        table("Trabajos pesados", (("Trabajo pesado", "4%", "2% R.I.", "2% R.I."),
                                  ("Trabajo menos pesado", "2%", "1% R.I.", "1% R.I."))),
    ))
    return f'<html><head><meta charset="utf-8"></head><body>{content}</body></html>'.encode()


@tagged("post_install", "-at_install", "previred_indicators")
class TestPreviredIndicators(TransactionCase):
    def test_form_action_updates_existing_fields(self):
        record = self.env["previred.indicator"].create({
            "name": "T251 synthetic period", "date": PERIOD, "capital_tasa_independiente": 10.44,
        })
        with patch.object(previred_indicator.requests, "get", return_value=Mock(content=publication())):
            action = record.action_scraping_previred()
        self.assertEqual(action["params"]["type"], "success")
        self.assertEqual(record.name, "T251 synthetic period")
        self.assertEqual(record.date, PERIOD)
        self.assertEqual(record.uf_value_on_month, 53100.45)
        self.assertEqual(record.uf_value_last_month, 52999.10)
        self.assertEqual((record.utm_value, record.uta_value), (81000, 972000))
        self.assertEqual((record.capital_tasa_dependiente, record.cargo_empleador), (11.17, 0.1))
        self.assertEqual(record.uno_tasa_pagar, 11.27)
        self.assertEqual(record.capital_tasa_independiente, 10.44)
        self.assertEqual((record.tasa_sis, record.expectativa_vida), (1.78, 0.73))
        self.assertEqual((record.tramo_a, record.tramo_b, record.tramo_c), (23000, 14000, 4500))

    def test_incomplete_or_mismatched_publication_preserves_record(self):
        record = self.env["previred.indicator"].create({
            "name": "T251 previous values", "date": PERIOD, "utm_value": 75000, "tasa_sis": 1.66,
        })
        for bad_html in (publication().replace(b"1,78%", b"-"), publication().replace(b"Enero 2099", b"Febrero 2099")):
            with self.subTest(), patch.object(
                previred_indicator.requests, "get", return_value=Mock(content=bad_html)
            ), self.assertRaises(UserError):
                record.action_scraping_previred()
        self.assertEqual((record.name, record.utm_value, record.tasa_sis), ("T251 previous values", 75000, 1.66))

    def test_isolated_service_uses_the_same_period_validation(self):
        model = self.env["previred.indicator"]
        copy = Mock()
        with patch.object(previred_indicator, "PUBLICATION_CACHE", copy), patch.object(
            previred_indicator.requests, "get",
            side_effect=previred_indicator.requests.ConnectionError(),
        ):
            copy.read_bytes.return_value = publication()
            self.assertEqual(model._steps_previred_values(PERIOD)["tasa_sis"], 1.78)
            with self.assertRaises(UserError):
                model._steps_previred_values(date(2099, 2, 19))

    def test_scheduler_validates_then_reuses_month_record(self):
        model = self.env["previred.indicator"]
        with patch.object(fields.Date, "today", return_value=PERIOD):
            with patch.object(previred_indicator.requests, "get", return_value=Mock(content=b"<html></html>")):
                with self.assertRaises(UserError):
                    model.cron_scraping_previred()
            self.assertFalse(model.search([("date", "=", PERIOD)]))
            with patch.object(previred_indicator.requests, "get", return_value=Mock(content=publication())):
                created = model.cron_scraping_previred()
                self.assertEqual(model.cron_scraping_previred(), created)
        self.assertEqual(created.tasa_sis, 1.78)
