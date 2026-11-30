"""Load Previred's published monthly indicators into the existing payroll master."""

import calendar
import re
import unicodedata
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

import requests
from bs4 import BeautifulSoup

from odoo import _, fields, models
from odoo.exceptions import UserError


URL = "https://www.previred.com/indicadores-previsionales/"
PUBLICATION_CACHE = Path("/srv/odoo-data/previred-public/indicadores.html")
MONTHS = (
    "enero", "febrero", "marzo", "abril", "mayo", "junio",
    "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre",
)
AFPS = ("capital", "cuprum", "habitat", "planvital", "provida", "modelo", "uno")
INTEGER = r"(?:[1-9][0-9]{0,2}(?:\.[0-9]{3})+|[0-9]+)"


def normalized(text):
    text = unicodedata.normalize("NFKD", text.casefold())
    return " ".join("".join(c for c in text if not unicodedata.combining(c)).split())


def month_name(day):
    return f"{MONTHS[day.month - 1]} {day.year}"


def month_end(day):
    return day.replace(day=calendar.monthrange(day.year, day.month)[1])


def uf_label(day):
    return f"al {day.day} de {MONTHS[day.month - 1]} del {day.year}:"


def single(items, label):
    if len(items) != 1:
        raise UserError(_("Previred entregó datos incompletos o ambiguos para %s.") % label)
    return items[0]


def number(text, kind):
    pattern = {
        "pesos": rf"\$\s*({INTEGER})",
        "uf": rf"\$\s*({INTEGER},[0-9]{{2}})",
        "rate": r"([0-9]+(?:[,.][0-9]+)?)\s*%(?:\s*r\.i\.)?",
    }[kind]
    match = re.fullmatch(pattern, normalized(text))
    if not match:
        raise UserError(_("Previred publicó un valor con formato inesperado: %s.") % text)
    raw = match[1]
    if kind != "rate":
        raw = raw.replace(".", "")
    value = Decimal(raw.replace(",", "."))
    if value <= 0 or (kind == "rate" and value > 100):
        raise UserError(_("Previred publicó un valor fuera del rango esperado: %s.") % text)
    return value


class IndicatorTables:
    def __init__(self, html):
        soup = BeautifulSoup(html, "lxml")
        self.tables = []
        for table in soup.find_all("table"):
            rows = [
                [normalized(cell.get_text(" ", strip=True))
                 for cell in row.find_all(("td", "th"), recursive=False)]
                for row in table.find_all("tr") if row.find_parent("table") is table
            ]
            if rows and rows[0]:
                self.tables.append((" ".join(rows[0]), rows[1:]))

    def section(self, title):
        return single([rows for heading, rows in self.tables if title in heading], title)

    def row(self, title, label, width, *, prefix=False):
        rows = self.section(title)
        matches = [
            row for row in rows if row and (row[0].startswith(label) if prefix else row[0] == label)
        ]
        cells = single(matches, label)
        if len(cells) != width:
            raise UserError(_("Previred cambió el formato de la fila %s.") % label)
        return cells[1:]


def indicator_values(html, period):
    """Validate the full publication before applying any fields to a record."""
    tables = IndicatorTables(html)
    end = month_end(period)
    previous = period.replace(day=1) - timedelta(days=1)
    published_periods = [
        row[0] for row in tables.section("valor utm uta") if len(row) == 3
    ]
    if published_periods != [month_name(period)]:
        raise UserError(_("La página de Previred no publica los indicadores de %s.") % month_name(period))
    utm, uta = [number(cell, "pesos") for cell in
                tables.row("valor utm uta", month_name(period), 3)]
    if uta != utm * 12:
        raise UserError(_("La UTA publicada por Previred no coincide con doce UTM."))
    values = {
        "uf_value_on_month": number(tables.row("valor uf", uf_label(end), 2)[0], "uf"),
        "uf_value_last_month": number(tables.row("valor uf", uf_label(previous), 2)[0], "uf"),
        "utm_value": utm,
        "uta_value": uta,
    }
    pesos = (
        ("rentas topes imponibles", "para afiliados a una afp", "tope_afiliados_afp"),
        ("rentas topes imponibles", "para afiliados al ips", "tope_afiliados_ips"),
        ("rentas topes imponibles", "para seguro de cesantia", "tope_seguro_cesantia"),
        ("rentas minimas imponibles", "trab. dependientes e independientes", "trab_dependiente_independiente"),
        ("rentas minimas imponibles", "menores de 18 y mayores de 65", "minor_and_major"),
        ("rentas minimas imponibles", "trabajadores de casa particular", "home_working"),
        ("rentas minimas imponibles", "para fines no remuneracionales", "not_refund_income"),
        ("ahorro previsional voluntario", "tope mensual", "tope_mensual_apv"),
        ("ahorro previsional voluntario", "tope anual", "tope_anual_apv"),
        ("deposito convenido", "tope anual", "tope_anual_deposito_convenido"),
    )
    for section, label, field in pesos:
        values[field] = number(tables.row(section, label, 2, prefix=True)[0], "pesos")
    for index, tramo in enumerate("abc", 1):
        amount, _rent = tables.row("asignacion familiar", f"{index} ({tramo})", 3)
        values[f"tramo_{tramo}"] = number(amount, "pesos")

    contributions = set()
    for afp in AFPS:
        worker, employer, total = [
            number(cell, "rate") for cell in tables.row("tasa cotizacion afp", afp, 4)
        ]
        if worker + employer != total:
            raise UserError(_("Las tasas AFP publicadas para %s no cuadran.") % afp)
        values[f"{afp}_tasa_dependiente"] = worker
        values[f"{afp}_tasa_pagar"] = total
        contributions.add(employer)
    # The current publication defines rates by coverage and has no separate
    # independent-worker column. Preserve the existing independent fields.
    values["cargo_empleador"] = single(list(contributions), "cargo empleador AFP")

    rates = (
        ("seguro social", "rentabilidad protegida", "renta_protegida"),
        ("seguro social", "expectativa de vida", "expectativa_vida"),
        ("seguro social", "seguro de invalidez y sobrevivencia", "tasa_sis"),
        ("distribucion del 7% salud", "ccaf", "ccaf_empleadores_afiliados"),
        ("distribucion del 7% salud", "fonasa", "fonasa_empleadores_afiliados"),
    )
    for section, label, field in rates:
        values[field] = number(tables.row(section, label, 2, prefix=True)[0], "rate")

    afc = "seguro de cesantia (afc)"
    employer, worker = tables.row(afc, "plazo indefinido", 3)
    values["plazo_indefinido_empleador"] = number(employer, "rate")
    values["plazo_indefinido_trabajador"] = number(worker, "rate")
    for label, field in (
        ("plazo fijo", "plazo_fijo_empleador"),
        ("plazo indefinido 11", "plazo_indefinido_empleador_more_11"),
        ("trabajador de casa particular", "trabajador_casa"),
    ):
        values[field] = number(tables.row(afc, label, 3, prefix=True)[0], "rate")
    for label, field in (("trabajo pesado", "trabajo_pesado"), ("trabajo menos pesado", "trabajo_menos_pesado")):
        total, employer, worker = [
            number(cell, "rate") for cell in tables.row("trabajos pesados", label, 4)
        ]
        if total != employer + worker:
            raise UserError(_("Las tasas de trabajos pesados publicadas por Previred no cuadran."))
        values[field + "_empleador"] = employer
        values[field + "_trabajador"] = worker
    return {field: float(value) for field, value in values.items()}


class PreviredIndicator(models.Model):
    _inherit = "previred.indicator"

    def _steps_previred_values(self, period):
        try:
            response = requests.get(URL, timeout=15)
            response.raise_for_status()
            html = response.content
        except requests.RequestException as exc:
            try:
                html = PUBLICATION_CACHE.read_bytes()
            except (FileNotFoundError, PermissionError):
                raise UserError(_("No fue posible consultar la publicación de Previred.")) from exc
        return indicator_values(html, period)

    def action_scraping_previred(self):
        self.ensure_one()
        self.check_access("write")
        if not self.date:
            raise UserError(_("Defina la fecha del período que desea actualizar."))
        self.write(self._steps_previred_values(self.date))
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": _("Indicadores Previred actualizados"),
                "message": month_name(self.date),
                "type": "success",
                "next": {"type": "ir.actions.client", "tag": "reload"},
            },
        }

    def cron_scraping_previred(self):
        today = fields.Date.today()
        start = today.replace(day=1)
        values = self._steps_previred_values(today)
        records = self.search([("date", ">=", start), ("date", "<=", month_end(today))])
        if len(records) > 1:
            raise UserError(_("Hay más de un indicador Previred para %s.") % month_name(today))
        if records:
            records.write(values)
            return records
        return self.create({
            "name": f"Indicadores Previred {month_name(today)}",
            "date": today,
            **values,
        })
