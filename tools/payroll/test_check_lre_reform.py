import unittest

from check_lre_reform import check, validate_template


class LreReformCheck(unittest.TestCase):
    def setUp(self):
        self.columns = ["1122", "1123", "1124", "4155", "4158", "4159", "4160", "5410"]
        self.header = ["Campo (%s)" % code for code in self.columns]
        self.row = ["0", "Si", "01/08/2025", "17800", "9000", "7200", "1000", "35000"]

    def test_sis_is_counted_once_and_licence_base_is_not_an_employer_contribution(self):
        self.assertTrue(check([self.header], [self.header, self.row])["passed"])
        bad = list(self.row)
        bad[-1] = "52800"
        self.assertFalse(check([self.header], [self.header, bad])["passed"])
        licence = list(self.row)
        licence[0] = "1200000"
        self.assertTrue(check([self.header], [self.header, licence])["passed"])

    def test_header_order_and_original_affiliation_are_not_inferred(self):
        with self.assertRaises(ValueError):
            check([self.header], [list(reversed(self.header)), self.row])
        missing = list(self.row)
        missing[2] = ""
        self.assertEqual(check([self.header], [self.header, missing])["issues"][0]["code"], "1124")

    def test_official_placeholder_row_is_template_metadata_only(self):
        placeholder = ["0", "0", "0", "", "0", "0", "0", ""]
        self.assertEqual(validate_template([self.header, placeholder])[1], self.columns)
        self.assertTrue(check([self.header, placeholder], [self.header, self.row])["passed"])
        self.assertFalse(check([self.header, placeholder], [self.header, placeholder])["passed"])
        with self.assertRaises(ValueError):
            validate_template([self.header, self.row])

    def test_affiliation_condition_cannot_be_template_placeholder(self):
        for condition in ("0", "1", "", "desconocido"):
            row = list(self.row)
            row[1] = condition
            self.assertIn({"row": 2, "code": "1123", "problem": "invalid_affiliation_condition"},
                          check([self.header], [self.header, row])["issues"])

    def test_ten_digit_amount_and_malformed_template(self):
        large = list(self.row)
        large[0] = "9999999999"
        self.assertTrue(check([self.header], [self.header, large])["passed"])
        large[0] += "9"
        self.assertFalse(check([self.header], [self.header, large])["passed"])
        with self.assertRaises(ValueError):
            check([self.header[:-2]], [self.header, self.row])


if __name__ == "__main__":
    unittest.main()
