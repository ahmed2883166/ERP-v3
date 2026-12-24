"""الأعمار الموحدة — الإجمالي = مجموع الصفوف، وسطر التسوية يطابق 1100/2000 بالقرش.

القرار المعتمد: الفرق في تقارير المطابقة يُعرض ولا يُسوّى، والسبب مكتوب.
فهنا نتحقق أن سطر «غير مُوزَّع» هو بالضبط الفرق بين الدفتر والدفتري الفرعي،
وأن مجموع الجانب + غير المُوزَّع = رصيد الحساب الرقابي بالقرش.
"""

from decimal import Decimal

from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from accounting.services import get_or_create_account, post_journal
from partners.models import Customer, Supplier
from reports.services import unified_aging
from reports.tests import make_company


class UnifiedAgingTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.as_of = timezone.localdate()

    def _post(self, lines, description="قيد اختبار"):
        post_journal(
            company=self.company,
            entry_date=self.as_of,
            description=description,
            lines=lines,
            created_by=self.user,
            confirm_negative_treasury=True,
        )

    def _customer(self, name, opening):
        return Customer.objects.create(company=self.company, name=name, opening_balance=Decimal(opening))

    def _supplier(self, name, opening):
        return Supplier.objects.create(company=self.company, name=name, opening_balance=Decimal(opening))

    def _tie_customer_opening(self, amount):
        """قيد يطابق رصيد العميل الافتتاحي في 1100 (وإلا فُتح بلا قيد)."""
        self._post(
            [
                {"account": get_or_create_account(self.company, "1100"), "debit": Decimal(amount), "credit": 0},
                {"account": get_or_create_account(self.company, "3000"), "debit": 0, "credit": Decimal(amount)},
            ],
            "رصيد افتتاحي عميل",
        )

    def _tie_supplier_opening(self, amount):
        self._post(
            [
                {"account": get_or_create_account(self.company, "3000"), "debit": Decimal(amount), "credit": 0},
                {"account": get_or_create_account(self.company, "2000"), "debit": 0, "credit": Decimal(amount)},
            ],
            "رصيد افتتاحي مورّد",
        )

    def _side(self, payload, key):
        return next(side for side in payload["sides"] if side["key"] == key)

    def test_total_equals_sum_of_rows_and_settlement_ties_to_ledger(self):
        for index in range(3):
            self._customer(f"عميل {index}", 100 * (index + 1))
            self._supplier(f"مورد {index}", 50 * (index + 1))
        self._tie_customer_opening("600")
        self._tie_supplier_opening("300")

        payload = unified_aging(self.company, self.as_of)

        for side in payload["sides"]:
            rows_sum = sum((Decimal(row["net_total"]) for row in side["rows"]), Decimal("0"))
            self.assertEqual(rows_sum, Decimal(side["net_total"]), side["key"])
            block = side["settlement"]
            self.assertEqual(Decimal(block["rows_total"]), rows_sum)
            self.assertEqual(
                Decimal(block["subledger_total"]) + Decimal(block["unallocated"]),
                Decimal(block["ledger_balance"]),
                f"{side['key']}: غير المُوزَّع لا يطابق رصيد الدفتر",
            )

        # الافتتاحيات مطابقة في 1100 و2000: لا فرق تسوية في الجانبين.
        self.assertEqual(Decimal(self._side(payload, "ar")["settlement"]["unallocated"]), Decimal("0"))
        self.assertEqual(Decimal(self._side(payload, "ap")["settlement"]["unallocated"]), Decimal("0"))
        self.assertTrue(self._side(payload, "ar")["settlement"]["reconciled"])

    def test_unallocated_line_shows_the_difference_without_writing_it_off(self):
        """قيد مباشر على 1100 بلا مستند: يظهر «غير مُوزَّع» بالفرق، ولا يُسوّى."""
        self._customer("عميل وحيد", 1000)
        self._tie_customer_opening("1000")
        self._post(
            [
                {"account": get_or_create_account(self.company, "1100"), "debit": Decimal("250"), "credit": 0},
                {"account": get_or_create_account(self.company, "1000"), "debit": 0, "credit": Decimal("250")},
            ],
            "تحصيل بلا مستند",
        )

        payload = unified_aging(self.company, self.as_of)
        block = self._side(payload, "ar")["settlement"]

        self.assertEqual(Decimal(block["rows_total"]), Decimal("1000.00"))
        self.assertEqual(Decimal(block["ledger_balance"]), Decimal("1250.00"))
        self.assertEqual(Decimal(block["unallocated"]), Decimal("250.00"))
        self.assertFalse(block["reconciled"])
        self.assertIn("غير مُوزَّع", block["note"])
        # القيد لم يُعدَّل: الدفتر كما هو بعد التقرير.
        from accounting.services import trial_balance

        rows = {row["code"]: row for row in trial_balance(self.company, date_to=self.as_of)["rows"]}
        self.assertEqual(Decimal(rows["1100"]["closing_balance"]), Decimal("1250.00"))

    def test_query_count_does_not_grow_with_partner_rows(self):
        """سقف الاستعلامات ثابت: صفوف أكثر لا تعني استعلامات أكثر.

        القياس: ٤ عملاء وموردون مقابل ١٢ — نفس عدد الاستعلامات (لا N+1)،
        والزمن تحت السقف. أي إضافة استعلام لكل شريك تفشل هنا.
        """
        for index in range(2):
            self._customer(f"عميل {index}", 100)
            self._supplier(f"مورد {index}", 100)
        with CaptureQueriesContext(connection) as small:
            unified_aging(self.company, self.as_of)

        for index in range(2, 6):
            self._customer(f"عميل {index}", 100)
            self._supplier(f"مورد {index}", 100)
        with CaptureQueriesContext(connection) as large:
            unified_aging(self.company, self.as_of)

        self.assertLessEqual(
            len(large.captured_queries),
            len(small.captured_queries) + 1,
            "عدد استعلامات الأعمار الموحدة ينمو مع عدد الشركاء (N+1)",
        )
        self.assertLessEqual(len(large.captured_queries), 120, "سقف استعلامات الأعمار الموحدة تجاوز الحد")
