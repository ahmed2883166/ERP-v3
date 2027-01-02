"""بنود قائمة التدفقات النقدية (طلب أحمد ٢ يناير).

قبل كده `cash_flow` كانت ترجّع وارد/صادر/صافي لكل نشاط بس، فالقارئ ما كانش
يشوف «تحصيل عملاء» أو «شراء أصل» أو «رأس مال مدفوع». الاختبار يثبت:
1) كل قسم بقى له `items` بحساب المقابل واسمه.
2) المجاميع ما اتغيّرتش: مجموع بنود القسم = وارد/صادر القسم، وصافي القسم
   زي ما كان بالظبط، والتحقق افتتاحي + صافي = ختامي لسه صفر.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import post_journal
from core.services import create_fiscal_year
from purchasing.tests import make_company
from reports.services import cash_flow


class CashFlowItemsTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.year = datetime.date.today().year
        create_fiscal_year(self.company, self.year)
        self.jan_from = datetime.date(self.year, 1, 2)
        self.jan_to = datetime.date(self.year, 1, 31)
        # رأس مال افتتاحي في أول يوم (خارج فترة القياس).
        self._post(datetime.date(self.year, 1, 1), [("1000", "100000", 0), ("3000", 0, "100000")])

    def _post(self, day, lines):
        return post_journal(
            company=self.company,
            entry_date=day,
            description="قيد اختبار",
            lines=[{"account": code, "debit": d, "credit": c} for code, d, c in lines],
            created_by=self.user,
        )

    def _flow(self):
        return cash_flow(self.company, self.jan_from, self.jan_to)

    def _items_by_code(self, result, section):
        return {item["code"]: item for item in result[section]["items"]}

    def test_items_sum_to_section_totals(self):
        day = datetime.date(self.year, 1, 10)
        self._post(day, [("1000", "5000", 0), ("1100", 0, "5000")])  # تحصيل عملاء
        self._post(day, [("2000", "3000", 0), ("1000", 0, "3000")])  # سداد مورد
        self._post(day, [("1400", "8000", 0), ("1000", 0, "8000")])  # شراء أصل نقدًا
        self._post(day, [("1000", "20000", 0), ("3100", 0, "20000")])  # زيادة رأس مال
        result = self._flow()
        for section in ("operating", "investing", "financing"):
            items = result[section]["items"]
            self.assertTrue(items, f"قسم {section} بلا بنود")
            inflow = sum(Decimal(item["inflows"]) for item in items)
            outflow = sum(Decimal(item["outflows"]) for item in items)
            self.assertEqual(inflow, Decimal(result[section]["inflows"]))
            self.assertEqual(outflow, Decimal(result[section]["outflows"]))
            self.assertEqual(inflow - outflow, Decimal(result[section]["net"]))
        self.assertEqual(result["check_difference"], "0.00")

    def test_item_names_and_codes_per_section(self):
        day = datetime.date(self.year, 1, 10)
        self._post(day, [("1000", "5000", 0), ("1100", 0, "5000")])
        self._post(day, [("2000", "3000", 0), ("1000", 0, "3000")])
        self._post(day, [("1400", "8000", 0), ("1000", 0, "8000")])
        self._post(day, [("1000", "20000", 0), ("3100", 0, "20000")])
        result = self._flow()

        operating = self._items_by_code(result, "operating")
        self.assertEqual(operating["1100"]["inflows"], "5000.00")
        self.assertEqual(operating["2000"]["outflows"], "3000.00")
        self.assertNotIn("", operating)  # مفيش بند «غير مصنّف» في الحالة النظيفة
        self.assertTrue(operating["1100"]["name"])

        investing = self._items_by_code(result, "investing")
        self.assertEqual(investing["1400"]["outflows"], "8000.00")

        financing = self._items_by_code(result, "financing")
        self.assertEqual(financing["3100"]["inflows"], "20000.00")

    def test_totals_unchanged_with_items(self):
        """نفس أرقام اختبار الأصل الآجل: البنود إضافة عرض لا تغيير حساب."""
        day = datetime.date(self.year, 1, 10)
        self._post(day, [("1400", "8000", 0), ("2000", 0, "8000")])
        self._post(datetime.date(self.year, 1, 20), [("2000", "8000", 0), ("1000", 0, "8000")])
        result = self._flow()
        self.assertEqual(result["investing"]["outflows"], "8000.00")
        self.assertEqual(result["investing"]["net"], "-8000.00")
        self.assertEqual(result["operating"]["net"], "0.00")
        self.assertEqual(result["net_cash_flow"], "-8000.00")
        self.assertEqual(result["check_difference"], "0.00")
        # البند يظهر تحت الاستثمارية بمبلغه واسمه «مرتبط بأصل» لا باسم الموردين،
        # ومفيش بند تشغيلي وهمي.
        origin_item = self._items_by_code(result, "investing")["origin"]
        self.assertEqual(origin_item["net"], "-8000.00")
        self.assertIn("أصل", origin_item["name"])
        self.assertEqual(result["operating"]["items"], [])
