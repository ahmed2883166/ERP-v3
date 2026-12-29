"""تصدير أعمار العملاء: عمود «مقدمات (2140)» وسطر إجماليه.

بعد أن صار عمود `advances` يعني «نقد إيصالات غير مخصص» وحده، والمقدمات غير
المستهلكة تُعرض في `advance_2140` (وعلى مستوى التقرير `advance_2140_total`)،
كان تصدير Excel/PDF يعرض «السلف» فقط فتضيع المقدمة من الملف المطبوع. يُضاف
العمود والإجمالي لأعمار العملاء وحدهم؛ أعمار الموردين بلا هذا الحقل تبقى كما
هي بلا عمود فارغ.
"""

from decimal import Decimal

from django.test import SimpleTestCase

from .export_specs import REPORT_SPECS


def _ar_payload(with_advance=True):
    row = {
        "customer_name": "عميل أ",
        "current": "1000.00",
        "1_30": "0.00",
        "31_60": "0.00",
        "61_90": "0.00",
        "over_90": "0.00",
        "total": "1000.00",
        "advances": "200.00",
        "net_total": "-4000.00",
        "overdue": "0.00",
    }
    payload = {
        "buckets": {"current": "1000.00", "1_30": "0.00", "31_60": "0.00", "61_90": "0.00", "over_90": "0.00"},
        "total": "1000.00",
        "advances": "200.00",
        "net_total": "-4000.00",
        "overdue": "0.00",
        "customers": [row],
    }
    if with_advance:
        row["advance_2140"] = "5000.00"
        payload["advance_2140_total"] = "5000.00"
    return payload


class ArAgingExportAdvanceTests(SimpleTestCase):
    def _document(self, key, payload):
        return REPORT_SPECS[key][1](payload)

    def test_ar_aging_export_includes_advance_2140_column_and_total(self):
        doc = self._document("ar-aging", _ar_payload())
        table = doc.sections[-1]
        keys = [column.key for column in table.columns]
        self.assertIn("advance_2140", keys, "عمود المقدمات غير المستهلكة لازم يظهر في التصدير")
        self.assertEqual(Decimal(str(table.totals["advance_2140"])), Decimal("5000.00"))
        # العمود قبل «الصافي» مباشرة: يُقرأ مع السلف ثم الصافي.
        self.assertEqual(keys[keys.index("advances") + 1], "advance_2140")
        self.assertEqual(keys[keys.index("advance_2140") + 1], "net_total")
        summary_labels = [line["label"] for line in doc.sections[0].rows]
        self.assertIn("مقدمات غير مستهلكة (2140)", summary_labels)

    def test_ap_aging_export_has_no_advance_column(self):
        payload = _ar_payload(with_advance=False)
        payload["suppliers"] = payload.pop("customers")
        doc = self._document("ap-aging", payload)
        keys = [column.key for column in doc.sections[-1].columns]
        self.assertNotIn("advance_2140", keys, "أعمار الموردين بلا عمود مقدمات فارغ")
        self.assertNotIn("advance_2140", doc.sections[-1].totals)
        summary_labels = [line["label"] for line in doc.sections[0].rows]
        self.assertNotIn("مقدمات غير مستهلكة (2140)", summary_labels)
