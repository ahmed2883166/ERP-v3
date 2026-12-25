"""توسيع تغطية دورة إقرارات القيمة المضافة."""

import calendar
import datetime
from decimal import Decimal

from django.test import TestCase, override_settings

from audit.models import AuditLog
from core.services import create_fiscal_year
from tax.models import VatReturn
from tax.services import create_vat_return, refresh_vat_return, settle_vat_return, submit_vat_return
from tax.tests import VatReturnTests


class VatReturnPeriodValidationTests(TestCase):
    """فترة الإقرار شهر كامل بالضبط: أول الشهر ← آخر يوم من الشهر نفسه.

    فترة جزئية (1–15 يناير) كانت تمرّ وتحجز مفتاح 2026-01 فيمنع
    الإقرار الصحيح عن يناير كاملًا؛ ونهاية في شهر آخر كانت تمرّ أيضًا.
    """

    def setUp(self):
        VatReturnTests.setUp(self)

    def test_partial_month_rejected_and_full_month_still_creatable(self):
        with self.assertRaisesMessage(ValueError, "آخر يوم من الشهر نفسه"):
            create_vat_return(self.company, datetime.date(2026, 1, 1), datetime.date(2026, 1, 15), user=self.user)
        self.assertEqual(VatReturn.objects.filter(company=self.company).count(), 0)
        # الفترة الجزئية المرفوضة لم تحجز المفتاح: يناير الكامل يُنشأ.
        vat = create_vat_return(self.company, datetime.date(2026, 1, 1), datetime.date(2026, 1, 31), user=self.user)
        self.assertEqual(vat.period_key, "2026-01")
        self.assertEqual(vat.period_start, datetime.date(2026, 1, 1))
        self.assertEqual(vat.period_end, datetime.date(2026, 1, 31))

    def test_end_in_different_month_rejected(self):
        with self.assertRaisesMessage(ValueError, "آخر يوم من الشهر نفسه"):
            create_vat_return(self.company, datetime.date(2026, 1, 1), datetime.date(2026, 2, 28), user=self.user)
        self.assertEqual(VatReturn.objects.filter(company=self.company).count(), 0)

    def test_end_one_day_short_rejected(self):
        with self.assertRaisesMessage(ValueError, "2026-01-31"):
            create_vat_return(self.company, datetime.date(2026, 1, 1), datetime.date(2026, 1, 30), user=self.user)
        self.assertEqual(VatReturn.objects.filter(company=self.company).count(), 0)

    def test_february_leap_year_last_day(self):
        # 2028 سنة كبيسة: آخر فبراير 29 لا 28.
        with self.assertRaisesMessage(ValueError, "2028-02-29"):
            create_vat_return(self.company, datetime.date(2028, 2, 1), datetime.date(2028, 2, 28), user=self.user)
        vat = create_vat_return(self.company, datetime.date(2028, 2, 1), datetime.date(2028, 2, 29), user=self.user)
        self.assertEqual(vat.period_key, "2028-02")

    def test_start_not_first_still_rejected(self):
        with self.assertRaisesMessage(ValueError, "أول الشهر"):
            create_vat_return(self.company, datetime.date(2026, 1, 2), datetime.date(2026, 1, 31), user=self.user)
        self.assertEqual(VatReturn.objects.filter(company=self.company).count(), 0)

    def test_partial_month_api_returns_400(self):
        resp = self.client.post(
            "/api/tax/vat-returns/",
            {"period_start": "2026-01-01", "period_end": "2026-01-15"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("آخر يوم من الشهر نفسه", resp.data["detail"])
        self.assertEqual(VatReturn.objects.filter(company=self.company).count(), 0)
        resp = self.client.post(
            "/api/tax/vat-returns/",
            {"period_start": "2026-01-01", "period_end": "2026-01-31"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["period_key"], "2026-01")


# ساعة مثبتة: التسويات تُؤرَّخ بنهاية الشهر التالي، وبعضها يقع بعد اليوم الحقيقي
# فيرفضه حارس «لا مستند مالي في المستقبل». تثبيت الساعة يجعل الفترات ماضية.
@override_settings(TEST_TODAY=datetime.date(2027, 6, 30))
class VatReturnExpansionTests(TestCase):
    def setUp(self):
        VatReturnTests.setUp(self)

    _post_purchase = VatReturnTests._post_purchase

    def _period(self, offset_months=0):
        year = self.today.year + (self.today.month - 1 + offset_months) // 12
        month = (self.today.month - 1 + offset_months) % 12 + 1
        start = datetime.date(year, month, 1)
        end = datetime.date(year, month, calendar.monthrange(year, month)[1])
        return start, end

    def test_consecutive_periods_each_own_return(self):
        self._post_purchase()
        start, end = self._period(0)
        first = create_vat_return(self.company, start, end, user=self.user)
        start2, end2 = self._period(1)
        second = create_vat_return(self.company, start2, end2, user=self.user)
        self.assertNotEqual(first.period_key, second.period_key)
        self.assertEqual(first.net_payable, Decimal("-140.00"))
        # الرصيد الدائن يُرحّل افتتاحيًا للشهر التالي (لا استرداد تلقائي)،
        # فإقرار الشهر الثاني يحمل الرصيد نفسه حتى يُستهلك.
        self.assertEqual(second.opening_balance, Decimal("-140.00"))
        self.assertEqual(second.net_payable, Decimal("-140.00"))

    def test_zero_net_return_submit_and_no_settlement(self):
        start, end = self._period(0)
        vat = create_vat_return(self.company, start, end, user=self.user)
        self.assertEqual(vat.net_payable, Decimal("0.00"))
        submit_vat_return(vat, user=self.user)
        with self.assertRaises(ValueError):
            settle_vat_return(
                vat, treasury_account=self.cash, settlement_date=end, user=self.user, allow_credit_refund=True
            )

    def test_draft_refresh_picks_late_invoice_submitted_unchanged(self):
        start, end = self._period(0)
        vat = create_vat_return(self.company, start, end, user=self.user)
        self.assertEqual(vat.input_tax, Decimal("0.00"))
        # قيد/فاتورة ضريبية بعد إنشاء الإقرار: المسودة تتحدث بالتحديث.
        self._post_purchase()
        refresh_vat_return(vat)
        vat.refresh_from_db()
        self.assertEqual(vat.input_tax, Decimal("140.00"))
        submit_vat_return(vat, user=self.user)
        # بعد التقديم: ترحيل فاتورة بتاريخ داخل الفترة مرفوض أصلًا
        # (fixes20) فلا يتغيّر الإقرار المقدم، والتحديث مرفوض.
        body = {
            "branch": self.branch.pk,
            "supplier": self.supplier.pk,
            "invoice_date": str(self.today),
            "lines": [{"product": self.product.pk, "quantity": "1", "unit_cost": "1000", "tax_rate": "14"}],
        }
        resp = self.client.post("/api/purchasing/invoices/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self.client.post(f"/api/purchasing/invoices/{resp.data['id']}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        with self.assertRaises(ValueError):
            refresh_vat_return(vat)
        vat.refresh_from_db()
        self.assertEqual(vat.input_tax, Decimal("140.00"))
        self.assertEqual(vat.net_payable, Decimal("-140.00"))

    def test_refundable_duplicate_settlement_prevented_and_audited(self):
        self._post_purchase()
        start, end = self._period(0)
        vat = create_vat_return(self.company, start, end, user=self.user)
        submit_vat_return(vat, user=self.user)
        settle_vat_return(
            vat, treasury_account=self.cash, settlement_date=end, user=self.user, allow_credit_refund=True
        )
        vat.refresh_from_db()
        # قيد التسوية بتاريخ التسوية الفعلي الممرَّر (هنا نهاية الفترة).
        self.assertEqual(vat.settlement_entry.entry_date, end)
        with self.assertRaises(ValueError):
            settle_vat_return(
                vat, treasury_account=self.cash, settlement_date=end, user=self.user, allow_credit_refund=True
            )
        self.assertTrue(AuditLog.objects.filter(resource_type="vat_return", object_id=vat.pk, action="submit").exists())
        self.assertTrue(AuditLog.objects.filter(resource_type="vat_return", object_id=vat.pk, action="post").exists())
        # إقرار فترة تالية مسترد يُسوّى مستقلًا (تسويات متعددة عبر الفترات).
        start2, end2 = self._period(1)
        vat2 = VatReturn.objects.create(
            company=self.company,
            period_key=start2.strftime("%Y-%m"),
            period_start=start2,
            period_end=end2,
            status=VatReturn.Status.SUBMITTED,
            net_payable=Decimal("-50"),
        )
        # تاريخ التسوية الفعلي هنا نهاية الفترة التالية، فقد يقع في
        # سنة مالية تالية (ديسمبر ← يناير) لا فترات لها بعد — تُنشأ
        # سنتها أولًا كما يحدث فعليًا قبل تسوية إقرار تلك السنة.
        create_fiscal_year(self.company, end2.year)
        # رصيد 2100 المدين المقابل للاسترداد (الإقرار الثاني مصنوع بلا فواتير).
        from accounting.services import get_or_create_account, post_journal

        post_journal(
            company=self.company,
            entry_date=end2,
            description="رصيد ضريبة مدخلات قابل للاسترداد — تجهيز اختبار",
            lines=[
                {
                    "account": get_or_create_account(self.company, "2100"),
                    "debit": Decimal("50"),
                    "credit": Decimal("0"),
                },
                {
                    "account": get_or_create_account(self.company, "5990"),
                    "debit": Decimal("0"),
                    "credit": Decimal("50"),
                },
            ],
            check_filed_vat_period=False,
        )
        settle_vat_return(
            vat2, treasury_account=self.cash, settlement_date=end2, user=self.user, allow_credit_refund=True
        )
        vat2.refresh_from_db()
        self.assertIsNotNone(vat2.settlement_entry)
        self.assertEqual(vat2.settlement_entry.entry_date, end2)

    def test_duplicate_return_same_period_prevented_with_alternative_path(self):
        start, end = self._period(0)
        first = create_vat_return(self.company, start, end, user=self.user)
        with self.assertRaisesMessage(ValueError, "يوجد إقرار بالفعل"):
            create_vat_return(self.company, start, end, user=self.user)
        self.assertEqual(VatReturn.objects.filter(company=self.company, period_key=first.period_key).count(), 1)
        # المسار البديل: تحديث المسودة نفسها ثم تقديمها — بلا إقرار ثانٍ.
        resp = self.client.post(f"/api/tax/vat-returns/{first.pk}/refresh/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        resp = self.client.post(f"/api/tax/vat-returns/{first.pk}/submit/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        with self.assertRaisesMessage(ValueError, "يوجد إقرار بالفعل"):
            create_vat_return(self.company, start, end, user=self.user)
