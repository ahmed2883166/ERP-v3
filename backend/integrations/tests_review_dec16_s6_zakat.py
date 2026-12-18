"""مراجعة 16 ديسمبر — القسم 6، البند 7 (79): الزكاة.

قبل الإصلاح: نسبة سالبة تُنتج زكاة سالبة تُعتمد وتُعلَّم «مسدد» بلا قيد
ولا حركة خزينة، وفترات متداخلة تُقبل فيُستحق الجزء المشترك مرتين،
واعتماد/سداد فترة مستقبلية يمرّ.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from integrations.models import ZakatReturn
from integrations.services import approve_zakat, pay_zakat
from integrations.tests import make_company

ZAKAT_URL = "/api/integrations/zakat-returns/"


class ZakatGuardTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user, self.approver = make_company(country="SA", currency="SAR")
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _create(self, start, end, rate="2.5", equity="1000000"):
        return self.client.post(
            ZAKAT_URL,
            {"period_start": start, "period_end": end, "rate": rate, "equity": equity},
            format="json",
        )

    def test_negative_rate_is_rejected(self):
        """المدخل الغلط بيترفض — لكن المستخدم **مش** بيحدد النسبة.

        بعد إصلاح 18 ديسمبر صارت النسبة تُحسب من أيام الفترة (المادة 15/2)
        وتُخزَّن للعرض فقط. الاختبار باقٍ لأن التحقق من المدى ما زال مطلوبًا
        لأي عميل قديم يرسل النسبة صراحةً.
        """
        resp = self._create("2026-01-01", "2026-12-31", rate="-5")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertFalse(ZakatReturn.objects.filter(company=self.company).exists())

    def test_overlapping_period_is_rejected(self):
        self.assertEqual(self._create("2026-01-01", "2026-12-31").status_code, 201)
        resp = self._create("2026-06-01", "2027-05-31")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(ZakatReturn.objects.filter(company=self.company).count(), 1)

    def test_approving_a_period_that_has_not_ended_is_refused(self):
        """فترة جارية أو مستقبلية: لا اعتماد ولا سداد قبل انتهائها."""
        today = datetime.date.today()
        start = (today - datetime.timedelta(days=30)).isoformat()
        end = (today + datetime.timedelta(days=60)).isoformat()
        resp = self._create(start, end)
        self.assertEqual(resp.status_code, 201, resp.content)
        obj = ZakatReturn.objects.get(pk=resp.data["id"])
        with self.assertRaises(ValueError):
            approve_zakat(obj, user=self.approver)
        obj.refresh_from_db()
        self.assertEqual(obj.status, ZakatReturn.Status.DRAFT)
        self.assertIsNone(obj.journal_entry)

    def test_zero_base_return_is_approved_without_entry(self):
        """وعاء صفر يُعتمد بمبلغ صفر بلا قيد ولا حركة خزينة.

        قبل 18 ديسمبر كان يُرفض، فيبقى الإقرار مسودة للأبد ولا توجد حالة
        «مستحق صفر» في السجل. المادة 27/3 تقول: لا وعاء يُحاسب عليه.
        """
        resp = self._create("2026-01-01", "2026-11-30", equity="0")
        self.assertEqual(resp.status_code, 201, resp.content)
        obj = ZakatReturn.objects.get(pk=resp.data["id"])
        self.assertEqual(obj.amount, Decimal("0.00"))
        approve_zakat(obj, user=self.approver)
        obj.refresh_from_db()
        self.assertEqual(obj.status, ZakatReturn.Status.APPROVED)
        self.assertEqual(obj.amount, Decimal("0.00"))
        self.assertIsNone(obj.journal_entry)
        self.assertIsNone(obj.payment_entry)
        self.assertFalse(obj.journal_entry_id)
        with self.assertRaises(ValueError) as ctx:
            pay_zakat(obj, treasury_account=None, user=self.approver)
        self.assertIn("لا يوجد مستحق", str(ctx.exception))

    def test_normal_return_still_approves_and_accrues(self):
        resp = self._create("2026-01-01", "2026-11-30", equity="1000000")
        obj = ZakatReturn.objects.get(pk=resp.data["id"])
        approve_zakat(obj, user=self.approver)
        obj.refresh_from_db()
        self.assertEqual(obj.status, ZakatReturn.Status.APPROVED)
        # 1,000,000 × 2.5 × 334 يومًا ÷ (354 × 100) = 23,587.57
        self.assertEqual(obj.amount, Decimal("23587.57"))
        self.assertIsNotNone(obj.journal_entry)
