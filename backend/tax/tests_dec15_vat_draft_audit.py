"""تعديل مسودة إقرار القيمة المضافة وحذفها لهما أثر في سجل التدقيق.

كان update() يحفظ التسوية وسببها بلا حدث، وperform_destroy() يحذف
الصف مباشرة متجاوزًا تسجيل الحذف، فمسؤول الشركة يغيّر أرقام مسودة أو
يمحوها بلا أثر بينما الإنشاء والتقديم والتسوية مسجّلون.
"""

from decimal import Decimal

from django.test import TestCase

from audit.models import AuditLog
from tax import tests as tax_tests
from tax.models import VatReturn
from tax.services import create_vat_return


class VatReturnDraftAuditTests(TestCase):
    def setUp(self):
        tax_tests.VatReturnTests.setUp(self)

    def _draft(self):
        return create_vat_return(self.company, self.month_start, self.month_end, user=self.user)

    def test_update_logs_old_and_new_values(self):
        vat = self._draft()
        resp = self.client.patch(
            f"/api/tax/vat-returns/{vat.pk}/",
            {"adjustment": "150.00", "adjustment_reason": "فرق فاتورة مرتجعة"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        log = AuditLog.objects.filter(resource_type="vat_return", object_id=str(vat.pk), action="update").latest("id")
        changes = {item["field"]: item for item in log.details["changes"]}
        self.assertEqual(changes["adjustment"]["old"], "0.00")
        self.assertEqual(changes["adjustment"]["new"], "150.00")
        self.assertEqual(changes["adjustment_reason"]["old"], "")
        self.assertEqual(changes["adjustment_reason"]["new"], "فرق فاتورة مرتجعة")
        # الصافي المستحق المحسوب داخل التعديل داخل التغييرات أيضًا.
        self.assertIn("net_payable", changes)
        self.assertEqual(log.user_id, self.user.pk)

    def test_update_without_real_change_logs_nothing(self):
        vat = self._draft()
        resp = self.client.patch(f"/api/tax/vat-returns/{vat.pk}/", {"adjustment": "0"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertFalse(
            AuditLog.objects.filter(resource_type="vat_return", object_id=str(vat.pk), action="update").exists()
        )

    def test_delete_logs_snapshot_before_row_disappears(self):
        vat = self._draft()
        VatReturn.objects.filter(pk=vat.pk).update(adjustment=Decimal("25.00"), adjustment_reason="تسوية اختبار")
        resp = self.client.delete(f"/api/tax/vat-returns/{vat.pk}/")
        self.assertEqual(resp.status_code, 204, resp.content)
        log = AuditLog.objects.filter(resource_type="vat_return", object_id=str(vat.pk), action="delete").latest("id")
        snapshot = log.details["snapshot"]
        self.assertEqual(snapshot["period_key"], vat.period_key)
        self.assertEqual(snapshot["status"], VatReturn.Status.DRAFT)
        self.assertEqual(snapshot["adjustment"], "25.00")
        self.assertEqual(snapshot["adjustment_reason"], "تسوية اختبار")
        self.assertEqual(log.user_id, self.user.pk)
