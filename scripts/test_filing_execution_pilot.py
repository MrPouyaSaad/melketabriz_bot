import unittest

from fastapi import HTTPException
from starlette.datastructures import FormData

from apps.web.dot_operations import PROPERTIES, filing_report


class FilingExecutionTests(unittest.TestCase):
    def test_report_row_limits_and_no_placeholders(self):
        codes = list(PROPERTIES)[:11]
        for count in (0, 5, 10, 11):
            with self.subTest(count=count):
                fields = []
                for code in codes[:count]:
                    fields.extend([("property_id", code), ("score", "50"),
                                   ("reason", "Follow up"), ("weakness", "Unverified")])
                if count == 11:
                    with self.assertRaises(HTTPException):
                        filing_report(FormData(fields))
                else:
                    options = filing_report(FormData(fields))
                    self.assertEqual(len(options), count)
                    self.assertTrue(all(x["disposition"] == "conditional" for x in options))
