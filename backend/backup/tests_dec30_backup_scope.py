"""نطاق النسخة صريح: «نسخة كاملة للتنصيب» ليست «نسخة شركة» (قرار ٣٠/١٢/٢٠٢٦).

اسم ملف النسخة يحمل الشركة التي طلبتها (`c<id>`) لكن محتواها قاعدة كل
الشركات. الشاشة كانت تعرضها كأنها نسخة الشركة، وهو وهم عزل: لو صار على
التنصيب أكثر من شركة، ملف «نسخة شركة» فيه بيانات الشركات الأخرى. هنا:

  * كل صف نسخة في الـAPI يحمل `scope = full_install` و`scope_label` بالنص
    الصريح، فلا تُقرأ في الواجهة كنسخة شركة.
  * تنزيل النسخة الكاملة يضع `X-Backup-Scope: full-install`، وتنزيل نسخة
    الشركة (التصدير المشفّر) يضع `X-Backup-Scope: company`.
"""

from django.test import SimpleTestCase, TestCase

from backup import services
from backup.serializers import BackupRunSerializer


class BackupScopeLabelTests(SimpleTestCase):
    def test_labels_are_explicit(self):
        self.assertEqual(services.FULL_INSTALL_BACKUP_LABEL, "نسخة كاملة للتنصيب (للمالك)")
        self.assertEqual(services.COMPANY_BACKUP_LABEL, "نسخة شركة (تصدير مشفّر)")

    def test_labels_are_distinct(self):
        self.assertNotEqual(services.FULL_INSTALL_BACKUP_LABEL, services.COMPANY_BACKUP_LABEL)


class BackupRunScopeTests(TestCase):
    def setUp(self):
        from core.models import Company, Currency

        currency = Currency.objects.get_or_create(code="EGP", defaults={"name_ar": "جنيه مصري", "symbol": "ج.م"})[0]
        self.company = Company.objects.create(name="شركة النطاق", currency=currency)

    def test_run_serializer_reports_full_install_scope(self):
        from backup.models import BackupRun

        run = BackupRun.objects.create(company=self.company, status=BackupRun.STATUS_OK, attempts=1)
        data = BackupRunSerializer(run, context={"request": None}).data
        self.assertEqual(data["scope"], "full_install")
        self.assertEqual(data["scope_label"], services.FULL_INSTALL_BACKUP_LABEL)
