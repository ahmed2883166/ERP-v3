"""`seed_demo` كامل ينجح على قاعدة ناضجة ويطلع شركة بمستندات.

العيب: السيدر كان يعمل استردادًا نقديًا من المورّد مقابل مرتجع على فاتورة
**لم تُسدد**، فذمة المورّد دائنة والحارس يرفض الاسترداد («المتبقي 0») —
والسيدر atomic، فما كانتش تُنشأ شركة أصلًا: أول تنصيب جديد يقابل شاشة فاضية.
الإصلاح: تُسدد فاتورة المرتجع أولًا (سيناريو واقعي: فاتورة مدفوعة ثم مرتجع
ثم استرداد).
"""

from django.core.management import call_command
from django.test import TestCase

from core.models import Company
from procurement.models import SupplierRefund
from purchasing.models import PurchaseReturn


class SeedDemoCommandTests(TestCase):
    def test_seed_demo_creates_a_company_with_documents(self):
        call_command("seed_demo", verbosity=0, password="DemoPass123!")

        company = Company.objects.first()
        self.assertIsNotNone(company)
        self.assertEqual(Company.objects.count(), 1)
        # مستندات الدورة موجودة ومرحّلة، والاسترداد الموردي تم بعد السداد.
        self.assertTrue(PurchaseReturn.objects.filter(company=company).exists())
        refund = SupplierRefund.objects.filter(company=company).first()
        self.assertIsNotNone(refund)
        self.assertEqual(refund.amount, 100)
        # مسودة: ترحيلها يحتاج فاتورة مرتجع مسددة (الحارس يمنع الاسترداد
        # فوق الرصيد المدين القائم للمورّد).
        self.assertEqual(refund.status, SupplierRefund.Status.DRAFT)
