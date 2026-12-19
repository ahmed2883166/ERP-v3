"""الاسترجاع على تنصيب نضيف: النسخة تعمل على قاعدة مترحّلة فاضية.

الوعد للعميل: «خُد نسختك، ولو السيرفر اتغيّر استرجعها». كان الاسترجاع يشترط
وجود الصفوف العامة (العملات والموديولات وأنواع المحتوى) بنفس أرقامها، فقاعدة
جديدة بعد `migrate` فقط ترفض النسخة برسالة «صفوف عامة غير موجودة».

الآن الصفوف العامة تُنقل مع الحزمة بمفتاحها الطبيعي (كود العملة، كود
الموديول، app_label+model لنوع المحتوى)، وتُطابق في الوجهة أو تُنشأ إن كانت
من البذور القياسية. لا بيانات عميل تُنقل بهذا.

هذه اختبارات قاعدة بيانات (TestCase) — تُشغَّل على PostgreSQL في CI.
"""

import tempfile
from pathlib import Path
from unittest import mock

from django.test import TransactionTestCase

from backup.company_export import export_company
from backup.company_restore import restore_company
from core import entitlements
from core.models import Company, Currency
from retail.tests import make_company

PASSWORD = "correct-horse-battery-staple"


class FreshInstallRestoreTests(TransactionTestCase):
    # TransactionTestCase لا TestCase: الاختبار يفرّغ القاعدة فعليًا
    # (TRUNCATE) ويريد أثر «تنصيب جديد»، والتفريغ داخل معاملة TestCase
    # يفشل بـ«pending trigger events».

    serialized_rollback = False

    def setUp(self):
        self.company, self.branch, self.admin = make_company()
        self.tmp = Path(tempfile.mkdtemp(prefix="fresh-restore-"))
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, True))
        self.path = self.tmp / "fresh.zip.enc"
        self.manifest = export_company(self.company, self.path, password=PASSWORD)

    def _wipe_to_fresh_install(self):
        """قاعدة مترحّلة بلا شركات وبلا عملات — حالة تنصيب جديد.

        `Company.delete()` المباشر يفشل بـProtectedError: جداول محاسبية
        (مثل `ChartOfAccount`) لها FK محمي إلى الشركة، وحذف الشركة يمر
        على جامع الحذف فيرفض. الحالة المطلوبة هنا هي «قاعدة بعد migrate
        فقط»، فنفرّغ الجداول المرتبطة بالشركة بـTRUNCATE … CASCADE
        (نفس أثر تنصيب جديد) بدل الحذف الكائني.
        """
        from django.apps import apps
        from django.db import connection

        tables = set()
        for model in apps.get_models():
            if any(field.name == "company" for field in model._meta.fields):
                tables.add(model._meta.db_table)
        tables.add(Company._meta.db_table)
        tables.add(Currency._meta.db_table)
        quoted = ", ".join(f'"{table}"' for table in sorted(tables))
        with connection.cursor() as cursor:
            cursor.execute(f"TRUNCATE {quoted} RESTART IDENTITY CASCADE")

    def test_manifest_carries_global_refs_by_natural_key(self):
        refs = self.manifest.get("global_refs") or {}
        self.assertIn("core.Currency", refs, "الحزمة لازم تحمل العملات المستخدمة")
        self.assertTrue(all("code" in row for row in refs["core.Currency"]))
        self.assertTrue(all("id" in row for row in refs["core.Currency"]))

    def test_restore_on_a_fresh_install_succeeds(self):
        totals = self.manifest["totals"]
        self._wipe_to_fresh_install()
        with mock.patch.object(entitlements, "verified_license", side_effect=entitlements.EntitlementError("لا ترخيص")):
            report = restore_company(self.path, target="new", password=PASSWORD)
        self.assertEqual(Company.objects.count(), 1)
        restored = Company.objects.get(pk=report["company_id"])
        self.assertTrue(Currency.objects.filter(code=self.company.currency.code).exists())
        self.assertEqual(restored.currency.code, self.company.currency.code)
        self.assertEqual(report["totals"]["sha256"], totals["sha256"], "ميزان المراجعة لازم يطابق النسخة")

    def test_restore_keeps_numbers_identical(self):
        totals = self.manifest["totals"]
        before_rows = dict(self.manifest["tables"])
        self._wipe_to_fresh_install()
        report = restore_company(self.path, target="new", password=PASSWORD)
        self.assertEqual(report["totals"], totals)
        # `report["tables"]` عدد الجداول التي تم التحقق منها، و`rows` مجموع
        # الصفوف المتوقعة — التحقق لكل جدول داخل `_verify` ويرفع استثناءً
        # عند أي فرق، فالباقي هنا تأكيد إجمالي.
        self.assertGreater(report["tables"], 0)
        self.assertEqual(report["rows"], sum(int(meta["rows"]) for meta in before_rows.values()))
