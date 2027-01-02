"""أداة فحص سلامة البيانات (check_data_integrity): أخطاء ظهرت على قاعدة حقيقية.

1. فحص «مستندات بلا قيد» كان يسقط بـAttributeError على أسماء الحقول النصية،
   فيطلع «تعذّر الفحص» بدل تقرير.
2. تحذيرات الفحص (مثل «سطور على حساب المراقبة بلا طرف») كانت تُحفظ في نتيجة
   الفحص ولا تُجمع في تقرير الشركة، فتظهر فروق بلا تفسير.
"""

import datetime

from django.test import TestCase

from accounting import data_integrity
from accounting.models import JournalEntry, JournalLine
from accounting.services import get_account
from partners.models import Customer
from purchasing.tests import make_company
from retail.models import SalesInvoice


class DataIntegrityDocumentsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.admin = make_company()

    def test_documents_check_reports_missing_entry_instead_of_crashing(self):
        """فاتورة مرحّلة بلا قيد تظهر كصف مراجعة، والفحص ما يسقطش."""
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            invoice_date=datetime.date(2026, 12, 20),
            customer=None,
            status=SalesInvoice.Status.POSTED,
        )
        result = data_integrity.check_documents(self.company)

        self.assertNotIn("error", result)
        numbers = {row["number"] for row in result["rows"]}
        self.assertIn(getattr(invoice, "number", "") or f"#{invoice.pk}", numbers)
        self.assertTrue(all(row["needs_review"] for row in result["rows"]))


class DataIntegrityWarningsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.admin = make_company()

    def test_check_warnings_reach_the_company_report(self):
        """سطور على حساب العملاء بلا طرف: التحذير يوصل لتقرير الشركة."""
        entry = JournalEntry.objects.create(
            company=self.company,
            branch=self.branch,
            number="JE-UNTAGGED",
            entry_date=datetime.date(2026, 12, 20),
            status=JournalEntry.Status.POSTED,
        )
        JournalLine.objects.create(
            entry=entry,
            account=get_account(self.company, "1100"),
            debit=250,
            credit=0,
            description="سطر بلا طرف",
        )

        report = data_integrity.run_checks(self.company, checks=["customer_balance"])
        result = report["checks"][0]

        self.assertTrue(
            any("بلا طرف" in warning for warning in report["warnings"]),
            report["warnings"],
        )
        # الصف الوحيد اللي بيطلب مراجعة هو «غير منسوب» — مفيش فرق منسوب لطرف.
        review = [row for row in result["rows"] if row["needs_review"]]
        self.assertEqual([row["partner_name"] for row in review], ["غير منسوب"])
        self.assertEqual(review[0]["gl_balance"], "250.00")
        self.assertFalse(report["ok"])

    def test_real_difference_on_a_tagged_line_is_still_reported(self):
        """سطر منسوب لطرف بلا مستند في كشفه = فرق حقيقي لازم يظهر."""
        customer = Customer.objects.create(company=self.company, name="عميل بفرق")
        entry = JournalEntry.objects.create(
            company=self.company,
            branch=self.branch,
            number="JE-TAGGED",
            entry_date=datetime.date(2026, 12, 21),
            status=JournalEntry.Status.POSTED,
        )
        JournalLine.objects.create(
            entry=entry,
            account=get_account(self.company, "1100"),
            debit=700,
            credit=0,
            description="سطر منسوب للعميل",
            customer=customer,
        )

        result = data_integrity.check_customer_balance(self.company)
        row = next(row for row in result["rows"] if row["partner_id"] == customer.pk)

        self.assertEqual(row["statement_balance"], "0.00")
        self.assertEqual(row["gl_balance"], "700.00")
        self.assertEqual(row["difference"], "-700.00")
        self.assertTrue(row["needs_review"])
        self.assertFalse(result["ok"])


class DataIntegrityClosedPeriodTests(TestCase):
    """قيود سنة مقفلة ليست فروقًا — العيب كان يظهر على كل شركة تقفل سنتها.

    الفحص كان يقارن تاريخ القيد بمدى الفترة المقفلة، فكل قيود السنة العادية
    (المرحّلة قبل الإقفال بأشهر) تُعلَّم كفروق ويطلع حكم الشركة فاشلًا. القاعدة
    الصحيحة: الفرق هو قيد **أُنشئ بعد** لحظة الإقفال بتاريخ داخل الفترة المقفلة.
    """

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.admin = make_company()
        cls.cash = get_account(cls.company, "1000")
        cls.capital = get_account(cls.company, "3000")

    def _entry(self, number, entry_date, created_at):
        entry = JournalEntry.objects.create(
            company=self.company,
            branch=self.branch,
            number=number,
            entry_date=entry_date,
            description="قيد اختبار إقفال الفترة",
            status=JournalEntry.Status.POSTED,
        )
        JournalLine.objects.create(entry=entry, account=self.cash, debit=100, credit=0)
        JournalLine.objects.create(entry=entry, account=self.capital, debit=0, credit=100)
        # created_at حقل auto_now_add: يُعاد ضبطه صراحةً لمحاكاة قيد قديم.
        JournalEntry.objects.filter(pk=entry.pk).update(created_at=created_at)
        entry.refresh_from_db()
        return entry

    def _close_year(self, closing_at):
        from core.models import FiscalYear

        # make_company تفتح سنوات مالية افتراضية؛ نستخدم سنة ٢٠٢٦ الموجودة إن وُجدت.
        year = FiscalYear.objects.filter(company=self.company, name="2026").first()
        if year is None:
            year = FiscalYear.objects.create(
                company=self.company,
                name="2026",
                start_date=datetime.date(2026, 1, 1),
                end_date=datetime.date(2026, 12, 31),
            )
        year.is_closed = True
        year.start_date = datetime.date(2026, 1, 1)
        year.end_date = datetime.date(2026, 12, 31)
        # لحظة الإقفال تُقرأ من قيد الإقفال (أو حدث التدقيق) — هنا قيد إقفال مُعلَّم.
        closing = self._entry("JE-CLOSE", datetime.date(2026, 12, 31), closing_at)
        year.closing_entry = closing
        year.save(update_fields=["closing_entry", "is_closed", "start_date", "end_date"])
        year.periods.update(is_closed=True, closed_by_year_close=True)
        return year

    def test_entries_posted_before_the_close_are_not_differences(self):
        old_entry = self._entry("JE-00001", datetime.date(2026, 3, 15), datetime.datetime(2026, 3, 15, 9, 0))
        self._close_year(datetime.datetime(2027, 1, 1, 10, 0))

        result = data_integrity.check_periods(self.company)

        self.assertEqual(result["rows_with_difference"], 0, result["rows"])
        self.assertTrue(result["ok"])
        notes = [row for row in result["rows"] if row["entry_id"] == old_entry.pk]
        self.assertTrue(notes, "القيد القديم لازم يظهر كملاحظة، لا يختفي بصمت")
        self.assertFalse(notes[0]["needs_review"])
        self.assertIn("ليس فرقًا", notes[0]["note"])

    def test_entry_posted_after_the_close_is_a_difference(self):
        self._close_year(datetime.datetime(2027, 1, 1, 10, 0))
        late = self._entry("JE-LATE", datetime.date(2026, 6, 1), datetime.datetime(2027, 2, 1, 10, 0))

        result = data_integrity.check_periods(self.company)

        flagged = [row for row in result["rows"] if row["needs_review"]]
        self.assertTrue(any(row["entry_id"] == late.pk for row in flagged), result["rows"])
        self.assertGreater(result["rows_with_difference"], 0)
        self.assertFalse(result["ok"])

    def test_whole_closed_year_reports_zero_differences(self):
        """الشرط اللي طلبه أحمد: سنة كاملة مقفلة بقيودها القديمة = صفر فروق."""
        for month in range(1, 13):
            self._entry(f"JE-{month:05d}", datetime.date(2026, month, 15), datetime.datetime(2026, month, 15, 9, 0))
        self._close_year(datetime.datetime(2027, 1, 1, 10, 0))

        result = data_integrity.check_periods(self.company)

        self.assertEqual(result["rows_with_difference"], 0, result["rows"])
        self.assertTrue(result["ok"])
