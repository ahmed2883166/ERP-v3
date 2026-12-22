"""زرع بيانات العرض يرفض لما الترخيص يمنع تفعيل نشاط لازم (٢٢ ديسمبر ٢٠٢٦).

قبل الإصلاح كان `seed_demo` يمسك `EntitlementError` من `activate_activity`،
يطبع تحذيرًا، ويكمل الزرع. النتيجة: شركة فيها فواتير مبيعات بلا موديول
retail، وأول عملية تفشل هي اعتماد الفاتورة برسالة «اعتماد فواتير المبيعات
متاح للمدير والمحاسب فقط» — وهي مضللة، لأن المستخدم admin ويملك
`retail:approve` فعلًا، والفاشل هو `module_is_active_for_permissions`.

الاختبار يثبت السلوكين معًا: الزرع يوقف برسالة صريحة، ولا يبقى في القاعدة
شركة ولا فاتورة (الزرع في معاملة واحدة فيتراجع كله).
"""

from unittest import mock

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase

from core.entitlements import EntitlementError
from core.models import Company
from retail.models import SalesInvoice


class SeedDemoLicenseGateTests(TestCase):
    def test_seed_aborts_and_leaves_nothing_when_activity_blocked(self):
        blocked = mock.patch(
            "core.entitlements.assert_activity_allowed",
            side_effect=EntitlementError("ملف الترخيص غير موجود"),
        )
        with blocked:
            with self.assertRaisesMessage(CommandError, "الزرع لم يبدأ"):
                call_command("seed_demo", password="Demo!Passw0rd2026", verbosity=0)
        self.assertEqual(Company.objects.count(), 0)
        self.assertEqual(SalesInvoice.objects.count(), 0)

    def test_seed_still_runs_when_activities_are_allowed(self):
        """ضابط: بنفس الكود، ترخيص سليم ⇒ الزرع يكمل ويطلع فواتير معتمدة."""
        call_command("seed_demo", password="Demo!Passw0rd2026", verbosity=0)
        self.assertEqual(Company.objects.count(), 1)
        posted = SalesInvoice.objects.filter(status=SalesInvoice.Status.POSTED, approved_by__isnull=False)
        self.assertTrue(posted.exists())
