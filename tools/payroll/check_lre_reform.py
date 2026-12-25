"""Compare a private LRE export with the actual Mi DT header template (read-only).

This is a preflight, not certification or submission to the DT. It never
reconstructs headers or infers employees' social-security affiliation dates.
Only row numbers and field codes appear in its output.
"""
import argparse
import csv
from datetime import datetime
import io
import json
from pathlib import Path
import re

NEW_CODES = {"1122", "1123", "1124", "4158", "4159", "4160"}
EMPLOYER_CODES = {"4151", "4152", "4131", "4154", "4155", "4157", "4158", "4159", "4160"}


def read_csv(path):
    raw = Path(path).read_bytes()
    try:
        content = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        content = raw.decode("cp1252")
    return list(csv.reader(io.StringIO(content), delimiter=";"))


def codes(headers):
    result = []
    for header in headers:
        match = re.search(r"\((\d{4})\)\s*$", header)
        if not match:
            raise ValueError("La plantilla contiene un encabezado sin código DT al final.")
        result.append(match.group(1))
    if len(set(result)) != len(result):
        raise ValueError("La plantilla contiene códigos DT duplicados.")
    return result


def validate_template(template_rows):
    if not template_rows:
        raise ValueError("La plantilla debe incluir encabezados.")
    headers = template_rows[0]
    columns = codes(headers)
    missing = (NEW_CODES | {"5410"}) - set(columns)
    if missing:
        raise ValueError("La plantilla aún no contiene los campos de reforma: " + ", ".join(sorted(missing)))
    # The real December template has an illustrative row with zeros in the
    # six new columns and empty cells everywhere else. Never use it as data.
    placeholders = ["0" if code in NEW_CODES else "" for code in columns]
    nonempty = [row for row in template_rows[1:] if any(value.strip() for value in row)]
    if nonempty and nonempty != [placeholders]:
        raise ValueError("La plantilla de referencia contiene filas de datos.")
    return headers, columns


def check(template_rows, export_rows):
    headers, columns = validate_template(template_rows)
    if not export_rows:
        raise ValueError("El archivo exportado debe incluir encabezados.")
    if export_rows[0] != headers:
        raise ValueError("Los encabezados o su orden difieren de la plantilla de Mi DT.")
    issues = []
    checked = 0
    for number, row in enumerate(export_rows[1:], 2):
        if not any(value.strip() for value in row):
            continue
        checked += 1
        if len(row) != len(columns):
            issues.append({"row": number, "problem": "column_count"})
            continue
        values = dict(zip(columns, row))
        amounts = {}
        for code, value in values.items():
            if code[0] not in "2345" and code != "1122":
                continue
            if not re.fullmatch(r"[0-9]{1,10}", value.strip()):
                issues.append({"row": number, "code": code, "problem": "integer_10_digits"})
            else:
                amounts[code] = int(value)
        condition = values["1123"].strip().casefold()
        if condition not in ("si", "sí", "no"):
            issues.append({"row": number, "code": "1123", "problem": "invalid_affiliation_condition"})
        if values["1124"].strip():
            try:
                datetime.strptime(values["1124"].strip(), "%d/%m/%Y")
            except ValueError:
                issues.append({"row": number, "code": "1124", "problem": "invalid_date"})
        elif condition in ("si", "sí"):
            issues.append({"row": number, "code": "1124", "problem": "missing_original_affiliation_date"})
        expected_codes = EMPLOYER_CODES & set(columns)
        if expected_codes <= amounts.keys() and "5410" in amounts:
            if amounts["5410"] != sum(amounts[code] for code in expected_codes):
                issues.append({"row": number, "code": "5410", "problem": "employer_total_mismatch"})
    return {"rows": checked, "issues": issues, "passed": not issues,
            "scope": "header, integer width, affiliation completeness and employer arithmetic; no DT submission"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--template", type=Path, required=True)
    parser.add_argument("--export", type=Path)
    args = parser.parse_args()
    try:
        template = read_csv(args.template)
        if args.export:
            report = check(template, read_csv(args.export))
        else:
            _, columns = validate_template(template)
            report = {"passed": True, "columns": len(columns), "reform_codes": sorted(NEW_CODES),
                      "scope": "template only; no export checked"}
    except ValueError as error:
        report = {"passed": False, "problem": str(error)}
    print(json.dumps(report, ensure_ascii=False))
    raise SystemExit(0 if report["passed"] else 1)


if __name__ == "__main__":
    main()
