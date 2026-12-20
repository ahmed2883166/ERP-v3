"""نسخة الشركة التي تُؤخذ لطلب التصفير — عزل الشركات في مسار التصفير.

الغرض: مدير شركة لا ينزّل نسخة قاعدة فيها كل الشركات (تلك لمالك التنصيب
وحده)، ولا يخرج من التصفير بلا نسخة يستعيد منها شركته. لذلك كل طلب
تصفير من مدير غير مالك يأخذ معه نسخة شركة وحدها (تصدير مشفّر)، ويحمّلها
صاحب الطلب وحده — قبل التأكيد وبعده، لأن الملف يبقى بعد المسح.
"""

import shutil
import tempfile
from datetime import timedelta
from pathlib import Path

from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from backup import export_crypto, services
from backup.models import ResetRequest
from backup.services import backup_dir, confirm_reset, request_reset
from core.models import User
from permissions.services import assign_role, seed_default_roles
from retail.tests import make_company

ADMIN_PASSWORD = "Manager-Pass-123456"


def _msg(resp):
    """رسالة فشل آمنة: FileResponse مالوش `.content` — قراءته كانت بتفشل
    الاختبار نفسه حتى لما الحالة 200."""
    return getattr(resp, "content", None) or b"<FileResponse>"


class ResetCompanyBackupTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.user.set_password(ADMIN_PASSWORD)
        self.user.save(update_fields=["password"])
        roles = seed_default_roles(self.company)
        assign_role(self.user, roles["admin"], self.company, self.branch)
        self.second = User.objects.create_user(
            username="admin-two",
            password="pass1234",
            role=User.Role.ADMIN,
            company=self.company,
            branch=self.branch,
        )
        assign_role(self.second, roles["admin"], self.company, self.branch)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        # مجلد نسخ الشركة في هذه الاختبارات مؤقت: يُحذف بعد كل اختبار.
        self.addCleanup(shutil.rmtree, backup_dir() / "companies" / f"c{self.company.pk}", True)

    def _request(self):
        data = request_reset(self.user)
        # نسخة الأمان الكاملة تُكتب في مجلد النسخ المشترك: تُحذف وحدها
        # (لا حذف جماعي — الاختبارات قد تعمل بالتوازي).
        self.addCleanup((backup_dir() / data["backup"]["filename"]).unlink, True)
        row = ResetRequest.objects.filter(user=self.user).order_by("-pk").first()
        return data, row

    def _company_path(self, filename):
        return backup_dir() / "companies" / f"c{self.company.pk}" / filename

    # -- الإنشاء -----------------------------------------------------------

    def test_manager_request_adds_company_scoped_copy(self):
        data, row = self._request()
        copy = data["company_backup"]
        self.assertIsNotNone(copy)
        # نسخة الشركة وحدها، لا نسخة قاعدة كاملة: حاوية تصدير الشركة
        # المشفّرة (ADMRAIL-EXP1) وليست pg_dump خامًا.
        path = self._company_path(copy["filename"])
        self.assertTrue(path.is_file())
        head = path.read_bytes()[: len(export_crypto.MAGIC)]
        self.assertTrue(export_crypto.is_encrypted(head), head[:16])
        self.assertNotEqual(head[:5], b"PGDMP")
        self.assertTrue(copy["filename"].startswith(f"erp-v3-company-c{self.company.pk}-"))
        self.assertTrue(copy["filename"].endswith(".zip.enc"))
        self.assertTrue(copy["download_url"].endswith(f"/backup/reset/{row.pk}/company-backup/"))
        self.assertEqual(row.company_backup_filename, copy["filename"])
        # كلمة سر الحزمة تُعرض مرة واحدة في الرد.
        self.assertTrue(copy.get("one_time_password"))
        # والنسخة الكاملة تبقى كما هي على السيرفر (لمالك التنصيب).
        self.assertEqual(data["backup"]["scope"], "full")

    def test_owner_request_has_no_company_copy(self):
        self.user.is_superuser = True
        self.user.save(update_fields=["is_superuser"])
        data, row = self._request()
        self.assertIsNone(data["company_backup"])
        self.assertEqual(row.company_backup_filename, "")

    # -- التحميل -----------------------------------------------------------

    def test_requester_downloads_company_copy(self):
        data, row = self._request()
        resp = self.client.get(f"/api/backup/reset/{row.pk}/company-backup/")
        self.assertEqual(resp.status_code, 200, _msg(resp))
        body = b"".join(resp.streaming_content)
        # الحاوية المشفّرة لتصدير الشركة، لا pg_dump خام.
        self.assertTrue(export_crypto.is_encrypted(body[: len(export_crypto.MAGIC)]))
        self.assertIn(data["company_backup"]["filename"], resp["Content-Disposition"])

    def test_other_admin_in_same_company_refused(self):
        _data, row = self._request()
        self.client.force_authenticate(user=self.second)
        resp = self.client.get(f"/api/backup/reset/{row.pk}/company-backup/")
        self.assertEqual(resp.status_code, 403, _msg(resp))

    def test_bad_filename_refused(self):
        _data, row = self._request()
        ResetRequest.objects.filter(pk=row.pk).update(company_backup_filename="../../etc/passwd")
        resp = self.client.get(f"/api/backup/reset/{row.pk}/company-backup/")
        self.assertEqual(resp.status_code, 400, _msg(resp))

    def test_expired_request_link_refused(self):
        """رابط قديم لا يبقى مفتاحًا دائمًا لنسخة مشفّرة.

        مهلة الرابط مستقلة عن مهلة رمز التأكيد (بند 137): يُقاس انتهاؤه
        بـ`company_backup_expires_at`، ومهلة الرمز وحدها لا تغلقه.
        """
        _data, row = self._request()
        ResetRequest.objects.filter(pk=row.pk).update(
            expires_at=timezone.now() - timedelta(minutes=1),
            company_backup_expires_at=timezone.now() - timedelta(minutes=1),
        )
        resp = self.client.get(f"/api/backup/reset/{row.pk}/company-backup/")
        self.assertEqual(resp.status_code, 410, _msg(resp))

    def test_new_request_invalidates_previous_link(self):
        """كل طلب جديد يُبطل ما قبله: نسخة وكلمة سر واحدة صالحة، لا اثنتان."""
        _first, first_row = self._request()
        second_data, second_row = self._request()
        old = self.client.get(f"/api/backup/reset/{first_row.pk}/company-backup/")
        self.assertEqual(old.status_code, 410, _msg(old))
        new = self.client.get(f"/api/backup/reset/{second_row.pk}/company-backup/")
        self.assertEqual(new.status_code, 200, _msg(new))
        self.assertTrue(second_data["company_backup"]["filename"])

    def test_symlink_in_company_folder_refused(self):
        """رابط رمزي داخل مجلد الشركة لا يُتبع إلى ملف خارجه."""
        data, row = self._request()
        target = self._company_path(data["company_backup"]["filename"])
        outside = Path(tempfile.mkdtemp(prefix="erp-v3-outside-")) / "outside.enc"
        outside.write_bytes(b"not a backup")
        self.addCleanup(shutil.rmtree, outside.parent, True)
        target.unlink()
        target.symlink_to(outside)
        resp = self.client.get(f"/api/backup/reset/{row.pk}/company-backup/")
        self.assertEqual(resp.status_code, 400, _msg(resp))

    def test_request_without_company_copy_refused(self):
        _data, row = self._request()
        ResetRequest.objects.filter(pk=row.pk).update(company_backup_filename="")
        resp = self.client.get(f"/api/backup/reset/{row.pk}/company-backup/")
        self.assertEqual(resp.status_code, 404, _msg(resp))

    # -- البقاء بعد التصفير ------------------------------------------------

    def test_copy_survives_reset_and_stays_downloadable(self):
        data, row = self._request()
        filename = data["company_backup"]["filename"]
        summary = confirm_reset(
            self.user, data["token"], ADMIN_PASSWORD, self.company.name, company_backup_acknowledged=True
        )
        # التصفير بيفضّي `core_user.branch_id` لكل حسابات الشركة الباقية،
        # فالكائن في الذاكرة بيفضل شايل فرعًا اتحذف — و`log_action` بياخد
        # فرع الفاعل من الكائن، فيكتب صف تدقيق بيشاور على فرع ميت ويفشل
        # فحص القيود. في الطلب الحقيقي المستخدم بيتقرأ من القاعدة فمفيش
        # المشكلة؛ هنا بنعيد قراءته قبل التنزيل.
        self.user.refresh_from_db()
        self.assertEqual(summary["company_backup"]["filename"], filename)
        # المسح يزيل صفوف الشركة (ومنها فهرس نسخها) ولا يمسّ الملف.
        self.assertTrue(self._company_path(filename).is_file())
        resp = self.client.get(f"/api/backup/reset/{row.pk}/company-backup/")
        self.assertEqual(resp.status_code, 200, _msg(resp))
        self.assertEqual(len(b"".join(resp.streaming_content)), self._company_path(filename).stat().st_size)

    def test_reset_works_when_audit_log_references_branch(self):
        """التصفير يفشل لو سجل تدقيق بيشاور على فرع (عيب منتج، مش عيب تست).

        `perform_wipe` كان بيفصل السجل عن الشركة بس؛ حذف الفرع بعدها كان
        بيرتطم بـ`audit_auditlog.branch_id`، فطلب تصفير أي شركة فيها حدث
        تدقيق على فرع كان يفشل بالكامل.
        """
        from audit.services import log_action

        log_action(
            user=self.user,
            company=self.company,
            action="post",
            resource_type="sales_invoice",
            object_id=1,
            label="فاتورة اختبار",
            details={"branch": self.branch.pk},
            branch=self.branch,
        )
        # الحالة اللي كانت بتفلت: حدث تدقيق **بلا شركة** وفرعه فرع هذه
        # الشركة (log_action بياخد الفرع من الفاعل لما مفيش شركة) — فلتر
        # «company_id = شركة» وحده كان يسيبه ويكسر حذف الفرع.
        log_action(
            user=self.user,
            company=None,
            action="restore",
            resource_type="restore",
            object_id=2,
            label="حدث نظامي على فرع الشركة",
        )
        data, row = self._request()
        summary = confirm_reset(
            self.user, data["token"], ADMIN_PASSWORD, self.company.name, company_backup_acknowledged=True
        )
        self.assertGreater(summary["total_deleted"], 0)
        # السجل نفسه باقٍ (الدليل لا يُمحى)، ومفصول عن الشركة والفرع المحذوفين.
        from audit.models import AuditLog

        entry = AuditLog.objects.filter(label="فاتورة اختبار").first()
        self.assertIsNotNone(entry)
        self.assertIsNone(entry.company_id)
        self.assertIsNone(entry.branch_id)
        system_entry = AuditLog.objects.filter(label="حدث نظامي على فرع الشركة").first()
        self.assertIsNotNone(system_entry)
        self.assertIsNone(system_entry.branch_id)
        self.assertIsNone(system_entry.company_id)
        self.assertTrue(self._company_path(data["company_backup"]["filename"]).is_file())

    def test_services_company_backup_root_used(self):
        data, _row = self._request()
        self.assertEqual(
            services.company_backup_root(self.company),
            backup_dir() / "companies" / f"c{self.company.pk}",
        )
        self.assertTrue(self._company_path(data["company_backup"]["filename"]).is_file())
