"""حارس البصمة في الاستعادة — لا استعادة لملف تغيّر بعد كتابته.

البصمة تُكتب بجوار كل نسخة يأخذها البرنامج (‎.sha256)، وكانت موجودة
بلا أن يقرأها أحد عند الاستعادة: ملف تلف جزئيًا يمر فحص الفهرس. هذا
الاختبار يثبت أن الفحص يقع **قبل** أي عمل على القاعدة، وأن حذف سطر
الفحص من `perform_restore` يُسقطه.
"""

from unittest.mock import patch

from django.test import TestCase

from backup import services
from core.models import User
from permissions.services import assign_role, seed_default_roles
from retail.tests import make_company
import os
import tempfile
from pathlib import Path


def _tmp_path(name):
    """مسار فريد لكل عملية اختبار: التشغيل المتوازي لا يتصادم على نفس ملف."""
    folder = Path(tempfile.gettempdir()) / f"erp-tests-{os.getpid()}"
    folder.mkdir(parents=True, exist_ok=True)
    return str(folder / name)


class RestoreChecksumGuardTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        roles = seed_default_roles(self.company)
        assign_role(self.user, roles["admin"], self.company, self.branch)

    def test_checksum_is_verified_before_any_restore_work(self):
        with (
            patch.object(
                services,
                "assert_backup_checksum",
                side_effect=services.BackupError("بصمة النسخة لا تطابق البصمة المسجّلة"),
            ) as guard,
            patch.object(services, "plain_backup") as plain,
        ):
            with self.assertRaises(services.BackupError) as ctx:
                services.perform_restore(_tmp_path("erp-v3-guard.dump"), actor=self.user)
        self.assertIn("بصمة", str(ctx.exception))
        # الفحص وقع فعلًا، وقبل أي فتح للحزمة أو مساس بالقاعدة.
        guard.assert_called_once()
        plain.assert_not_called()

    def test_restore_refuses_without_company_wide_backup_permission(self):
        viewer = User.objects.create_user(
            username="viewer-guard",
            password="pass1234",
            role=User.Role.VIEWER,
            company=self.company,
            branch=self.branch,
        )
        roles = seed_default_roles(self.company)
        assign_role(viewer, roles["viewer"], self.company, self.branch)
        with self.assertRaises(services.BackupNotAllowed):
            services.perform_restore(_tmp_path("erp-v3-guard.dump"), actor=viewer)
