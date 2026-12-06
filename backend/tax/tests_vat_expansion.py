"""توسيع تغطية دورة إقرارات القيمة المضافة."""

import calendar
import datetime
from decimal import Decimal

from django.test import TestCase

from audit.models import AuditLog
from tax.models import VatReturn
from tax.services import create_vat_return, refresh_vat_return, settle_vat_return, submit_vat_return
from tax.tests import VatReturnTests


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
        self.assertEqual(second.net_payable, Decimal("0.00"))

    def test_zero_net_return_submit_and_no_settlement(self):
        start, end = self._period(0)
        vat = create_vat_return(self.company, start, end, user=self.user)
        self.assertEqual(vat.net_payable, Decimal("0.00"))
        submit_vat_return(vat, user=self.user)
        with self.assertRaises(ValueError):
            settle_vat_return(vat, treasury_account=self.cash, user=self.user)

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
        # بعد التقديم: فاتورة/مرتجع لاحق لا يغيّر الإقرار المقدم،
        # والتحديث مرفوض.
        self._post_purchase()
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
        settle_vat_return(vat, treasury_account=self.cash, user=self.user)
        with self.assertRaises(ValueError):
            settle_vat_return(vat, treasury_account=self.cash, user=self.user)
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
        settle_vat_return(vat2, treasury_account=self.cash, user=self.user)
        vat2.refresh_from_db()
        self.assertIsNotNone(vat2.settlement_entry)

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
