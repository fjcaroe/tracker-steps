"""Transform the original vendor CSV to the December 2026 DT template."""

import csv
import io
import re
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path


NEW_CODES = {"1122", "1123", "1124", "4158", "4159", "4160"}
RULE_CODES = ("SIS", "RENT_PROT", "EXP_VIDA", "AFP_EMP")
HEADER = Path(__file__).with_name("official_header.csv")


def code(header):
    matches = re.findall(r"\((\d{4})\)", header)
    return matches[-1] if matches else None


def integer(value):
    number = Decimal(str(value or 0))
    if not number.is_finite() or number != number.to_integral_value():
        raise ValueError("Importe LRE no entero")
    return int(number)


def rule_amount(value):
    number = Decimal(str(value or 0))
    if not number.is_finite() or number < 0:
        raise ValueError("Importe previsional inválido")
    # Simple Digital's export converts these stored rule totals to integers.
    return int(number)


def proportional_medical_base(medical_base, taxable, ceiling):
    """Apply the monthly joint taxable ceiling proportionally."""
    medical_base = Decimal(str(medical_base))
    taxable = Decimal(str(taxable))
    ceiling = Decimal(str(ceiling))
    if medical_base <= 0 or taxable < 0 or ceiling <= 0:
        raise ValueError("Base imponible o tope previsional inválido")
    combined = medical_base + taxable
    if combined > ceiling:
        medical_base *= ceiling / combined
    return int(medical_base.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def reform_row(values, rules, affiliation, affiliation_date, medical_base):
    """Move the stored contributions out of the former aggregate columns."""
    sis, protected, life, capital = [rule_amount(rules.get(key)) for key in RULE_CODES]
    previous_sis = integer(values["4155"])
    previous_voluntary = integer(values["4157"])
    if previous_sis != sis + protected or previous_voluntary < life + capital:
        raise ValueError("La composición de aportes del proveedor cambió")
    if affiliation not in ("Si", "No"):
        raise ValueError("Falta la condición SSP")
    if affiliation == "Si" and not affiliation_date:
        raise ValueError("Falta la fecha original SSP")
    if integer(medical_base) < 0:
        raise ValueError("Base FAPP negativa")
    if affiliation == "No" and (protected or life or capital or medical_base):
        raise ValueError("Hay aportes o base FAPP para una condición SSP No")
    values = dict(values)
    values.update({
        "1122": integer(medical_base),
        "1123": affiliation,
        "1124": affiliation_date if affiliation == "Si" else "",
        "4155": sis,
        "4157": previous_voluntary - life - capital,
        "4158": protected,
        "4159": life,
        "4160": capital,
    })
    values["5410"] = sum(integer(v) for k, v in values.items() if k.startswith("41"))
    return values


def translate_csv(content, inputs):
    """Inputs are in the exact order of the payslips passed to the vendor."""
    with HEADER.open(encoding="utf-8", newline="") as source:
        official = next(csv.reader(source, delimiter=";"))
    rows = list(csv.reader(io.StringIO(content), delimiter=";"))
    if not rows:
        raise ValueError("El proveedor no generó encabezados")
    old_codes = [code(header) for header in rows[0]]
    new_codes = [code(header) for header in official]
    if (None in old_codes or len(set(old_codes)) != len(old_codes)
            or set(old_codes) != set(new_codes) - NEW_CODES):
        raise ValueError("Los códigos de la fuente no coinciden con la plantilla DT")
    if len(rows) != len(inputs) + 1:
        raise ValueError("El número de filas de la fuente no coincide con las liquidaciones")
    output = io.StringIO(newline="")
    writer = csv.writer(output, delimiter=";")
    writer.writerow(official)
    for row, data in zip(rows[1:], inputs):
        if len(row) != len(old_codes):
            raise ValueError("Fila de origen con cantidad incorrecta de campos")
        values = dict(zip(old_codes, row))
        values = reform_row(values, **data)
        writer.writerow([values[k] for k in new_codes])
    return output.getvalue()
