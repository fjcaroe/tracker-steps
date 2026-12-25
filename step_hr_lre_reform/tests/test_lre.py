import csv
import io
from odoo.tests import tagged
from odoo.tests.common import TransactionCase

from ..tools.lre import (
    HEADER, NEW_CODES, code, proportional_medical_base, reform_row, translate_csv,
)


@tagged("post_install", "-at_install")
class TestLre(TransactionCase):
    def test_official_header_and_employer_contributions(self):
        with HEADER.open(encoding="utf-8", newline="") as stream:
            header = next(csv.reader(stream, delimiter=";"))
        old = [label for label in header if code(label) not in NEW_CODES]
        amounts = {"4155": 26800, "4157": 9500, "4151": 24000, "4152": 10000}
        source = io.StringIO()
        writer = csv.writer(source, delimiter=";")
        writer.writerow(old)
        writer.writerow([amounts.get(code(label), 0) for label in old])
        rules = {"SIS": 17800, "RENT_PROT": 9000, "EXP_VIDA": 7200, "AFP_EMP": 1000}
        result = translate_csv(source.getvalue(), [{
            "rules": rules, "affiliation": "Si", "affiliation_date": "01/08/2025",
            "medical_base": 0,
        }])
        rows = list(csv.reader(io.StringIO(result), delimiter=";"))
        self.assertEqual(rows[0], header)
        self.assertEqual(len(rows[1]), 153)
        values = dict(zip(map(code, header), rows[1]))
        self.assertEqual([values[key] for key in (
            "1122", "1123", "1124", "4155", "4157", "4158", "4159", "4160", "5410")],
            ["0", "Si", "01/08/2025", "17800", "1300", "9000", "7200", "1000", "70300"])

    def test_full_month_medical_leave(self):
        result = reform_row({"4155": 21360, "4157": 8640},
            {"SIS": 21360, "EXP_VIDA": 8640}, "Si", "01/08/2025", 1200000)
        self.assertEqual([result[key] for key in ("1122", "4155", "4157", "4158", "4159", "4160", "5410")],
            [1200000, 21360, 0, 0, 8640, 0, 30000])

    def test_ceiling_and_missing_affiliation(self):
        self.assertEqual(proportional_medical_base(400000, 800000, 2000000), 400000)
        self.assertEqual(proportional_medical_base(400000, 800000, 1000000), 333333)
        with self.assertRaises(ValueError):
            reform_row({"4155": 0, "4157": 0}, {}, "Si", "", 0)
        with self.assertRaises(ValueError):
            reform_row({"4155": 500, "4157": 0}, {"SIS": 0}, "No", "", 0)
