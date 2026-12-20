"""fixes25 G6: التصفير مقيّد بشركة الطالب وسجل التدقيق لا يُمحى.

مدير شركة واحدة كان يمحو بيانات كل الشركات وأولها سجل التدقيق.
الآن: بيانات شركته وحدها تُمسح، والشركة الأخرى ببياناتها ومستخدميها
سليمة، وصفوف التدقيق كلها باقية (صفوف الشركة المحذوفة مفصولة عنها).
"""

import hashlib
from datetime import timedelta
from unittest.mock import patch

from django.test import TestCase
from django.utils import timezone

from audit.models import AuditLog
from audit.services import log_action
from backup.models import ResetRequest
from backup.services import backup_dir, confirm_reset, deletion_summary, perform_wipe
from core.models import Company, User
from retail.models import Product
from retail.tests import make_company

ADMIN_PASSWORD = "ResetPass123"


class CompanyScopedWipeTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.user.set_password(ADMIN_PASSWORD)
        self.user.save(update_fields=["password"])
        self.product = Product.objects.create(company=self.company, name="صنف أ", sku="A1")
        self.other = Company.objects.create(name="شركة أخرى", currency=self.company.currency)
        self.other_product = Product.objects.create(company=self.other, name="صنف ب", sku="B1")
        self.other_user = User.objects.create_user(
            username="other-admin",
            password="other12345",
            role=User.Role.ADMIN,
            company=self.other,
        )
        log_action(
            user=self.user,
            company=self.company,
            action="create",
            resource_type="product",
            label="صنف أ",
        )
        log_action(
            user=self.other_user,
            company=self.other,
            action="create",
            resource_type="product",
            label="صنف ب",
        )

    def test_wipe_only_own_company_and_keeps_audit(self):
        audit_before = AuditLog.objects.count()
        self.assertGreaterEqual(audit_before, 2)
        summary = perform_wipe(self.company, actor=self.user)
        # شركة الطالب وبياناتها ذهبت، والأخرى كاملة.
        self.assertFalse(Company.objects.filter(pk=self.company.pk).exists())
        self.assertTrue(Company.objects.filter(pk=self.other.pk).exists())
        self.assertFalse(Product.objects.filter(pk=self.product.pk).exists())
        self.assertTrue(Product.objects.filter(pk=self.other_product.pk).exists())
        self.assertEqual(summary["remaining"], {})
        # سجل التدقيق لم يُمحَ: كل الصفوف باقية، وصفوف الشركة
        # المحذوفة مفصولة عنها وصفوف الأخرى مرتبطة بها.
        self.assertEqual(AuditLog.objects.count(), audit_before)
        self.assertTrue(AuditLog.objects.filter(label="صنف أ", company__isnull=True).exists())
        self.assertTrue(AuditLog.objects.filter(label="صنف ب", company=self.other).exists())
        # مستخدم الشركة المحذوفة باقٍ بلا شركة، ومستخدم الأخرى كما هو.
        self.user.refresh_from_db()
        self.assertIsNone(self.user.company)
        self.other_user.refresh_from_db()
        self.assertEqual(self.other_user.company_id, self.other.pk)

    def test_deletion_summary_counts_own_company_only(self):
        summary = deletion_summary(self.company)
        self.assertEqual(summary["by_model"].get("retail.Product"), 1)
        self.assertEqual(summary["by_model"].get("core.Company"), 1)
        self.assertNotIn("audit.AuditLog", summary["by_model"])

    def test_confirm_reset_scoped_and_reset_event_survives(self):
        token = "g6-reset-token"
        # البند 92: المسح يشترط وجود نسخة الطلب على القرص بحجمها المسجّل.
        (backup_dir() / "auto.dump").write_bytes(b"x")
        self.addCleanup((backup_dir() / "auto.dump").unlink, True)
        ResetRequest.objects.create(
            user=self.user,
            token_hash=hashlib.sha256(token.encode("utf-8")).hexdigest(),
            company_name=self.company.name,
            company_id=self.company.pk,
            backup_filename="auto.dump",
            backup_size=1,
            backup_created_at=timezone.now(),
            expires_at=timezone.now() + timedelta(minutes=10),
        )
        summary = confirm_reset(self.user, token, ADMIN_PASSWORD, self.company.name)
        self.assertGreater(summary["total_deleted"], 0)
        self.assertTrue(Company.objects.filter(pk=self.other.pk).exists())
        self.assertTrue(Product.objects.filter(pk=self.other_product.pk).exists())
        # حدث التصفير نفسه باقٍ في سجل التدقيق بعد حذف الشركة.
        self.assertTrue(AuditLog.objects.filter(action="reset", company__isnull=True).exists())

    def test_request_reset_summary_scoped(self):
        fake_backup = {"filename": "auto.dump", "size": 1}
        with patch("backup.services.create_auto_backup", return_value=fake_backup):
            from backup.services import request_reset

            data = request_reset(self.user)
        self.assertEqual(data["counts"]["by_model"].get("retail.Product"), 1)
        self.assertEqual(data["counts"]["by_model"].get("core.Company"), 1)
