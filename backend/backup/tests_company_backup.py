"""اختبارات النسخ الاحتياطي والاسترجاع لكل شركة لوحدها.

الغرض: إثبات أن الاسترجاع يعمل فعلًا — شركتان ببيانات مختلفة، نسخة من
الأولى، استرجاع إلى شركة جديدة، والبيانات مطابقة والأصلية لم تُلمس.
ومعه حراس الأمان: ملف تالف يُرفض، استبدال بلا رمز تأكيد يُرفض، شركة
فيها قيود مرحّلة لا تُستبدل بلا تأكيد أقوى، وأي فشل جزئي يتراجع كله.
"""

import io
import json
import shutil
import tempfile
import zipfile
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from django.core.files.base import ContentFile
from django.test import TransactionTestCase, override_settings
from django.contrib.contenttypes.models import ContentType
from rest_framework.test import APIClient

from accounting.models import ChartOfAccount, JournalEntry, JournalLine
from attachments.models import Attachment
from backup import company_restore
from backup.company_export import export_company, trial_balance

from backup.company_restore import CompanyBackupError, confirmation_code, restore_company
from backup.models import CompanyBackup
from core.models import Branch, Company, User
from partners.models import Customer
from permissions.models import Role
from permissions.services import assign_role, seed_default_roles
from accounting.services import seed_default_chart
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import activate_activity, activate_core_modules
from retail.tests import make_company

PASSWORD = "correct-horse-battery-staple"


def open_zip(path):
    """الحزمة مشفرة: تُفك في الذاكرة قبل قراءتها كـZIP."""
    from backup import export_crypto

    data = export_crypto.decrypt_bytes(Path(path).read_bytes(), PASSWORD)
    return zipfile.ZipFile(io.BytesIO(data))


def make_second_company(tag):
    """شركة ثانية كاملة الإعداد بمستخدم باسم فريد (make_company يحجز admin)."""
    company = create_company_with_setup(name=unique_company_name())
    seed_default_chart(company)
    activate_core_modules(company)
    activate_activity(company, "retail")
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    user = User.objects.create_user(
        username=f"admin-{tag}",
        password="pass1234",
        role=User.Role.ADMIN,
        company=company,
        branch=branch,
    )
    assign_role(user, roles["admin"], company, branch)
    return company, branch, user


def _add_data(company, branch, user, tag, amount="1500.25"):
    """بيانات شركة مميزة: قيد مرحّل، عميل، ومرفق."""
    debit = ChartOfAccount.objects.filter(company=company, kind="asset").first()
    credit = ChartOfAccount.objects.filter(company=company, kind="revenue").first()
    entry = JournalEntry.objects.create(
        company=company, branch=branch, entry_date="2026-12-01", description=f"بيع {tag}", created_by=user
    )
    JournalLine.objects.create(entry=entry, account=debit, debit=Decimal(amount))
    JournalLine.objects.create(entry=entry, account=credit, credit=Decimal(amount))
    customer = Customer.objects.create(company=company, name=f"عميل {tag}")
    content_type = ContentType.objects.get_for_model(Customer)
    attachment = Attachment(
        company=company, content_type=content_type, object_id=customer.pk, original_name=f"{tag}.txt"
    )
    attachment.file.save(f"{tag}.txt", ContentFile(tag.encode("utf-8")), save=True)
    return entry, customer, attachment


class CompanyBackupRestoreTests(TransactionTestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.other, self.other_branch, self.other_user = make_second_company("b")
        self.entry, self.customer, self.attachment = _add_data(self.company, self.branch, self.user, "الأولى")
        _add_data(self.other, self.other_branch, self.other_user, "الثانية", amount="777.00")
        self.tmp = Path(tempfile.mkdtemp(prefix="company-backup-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.path = self.tmp / "acme.zip.enc"

    def _counts(self, company):
        return {
            "accounts": ChartOfAccount.objects.filter(company=company).count(),
            "entries": JournalEntry.objects.filter(company=company).count(),
            "lines": JournalLine.objects.filter(entry__company=company).count(),
            "customers": Customer.objects.filter(company=company).count(),
            "attachments": Attachment.objects.filter(company=company).count(),
            "branches": Branch.objects.filter(company=company).count(),
            "users": User.objects.filter(company=company).count(),
        }

    def test_export_contains_only_that_company(self):
        manifest = export_company(self.company, self.path, password=PASSWORD)
        with open_zip(self.path) as archive:
            rows = [json.loads(line) for line in archive.read("data/partners.Customer.jsonl").decode().splitlines()]
        self.assertEqual({row["name"] for row in rows}, {"عميل الأولى"})
        self.assertEqual(manifest["company"]["id"], self.company.pk)
        self.assertEqual(manifest["totals"]["total_debit"], manifest["totals"]["total_credit"])

    def test_export_excludes_secrets(self):
        export_company(self.company, self.path, password=PASSWORD)
        with open_zip(self.path) as archive:
            users = [json.loads(line) for line in archive.read("data/core.User.jsonl").decode().splitlines()]
            manifest = json.loads(archive.read("manifest.json"))
        self.assertTrue(users)
        for row in users:
            self.assertNotIn("password", row)
            self.assertNotIn("pending_email_token_hash", row)
        self.assertIn("core.User", manifest["excluded_fields"])
        self.assertIn("password", manifest["excluded_fields"]["core.User"])
        self.assertIn("core.MfaDevice", manifest["excluded_models"])

    def test_restore_to_new_company_matches_and_leaves_original(self):
        before = self._counts(self.company)
        other_before = self._counts(self.other)
        source_totals = trial_balance(self.company)
        export_company(self.company, self.path, password=PASSWORD)

        report = restore_company(self.path, target="new", password=PASSWORD)

        restored = Company.objects.get(pk=report["company_id"])
        self.assertNotEqual(restored.pk, self.company.pk)
        self.assertIn("مستعادة", restored.name)
        self.assertEqual(self._counts(restored), before)
        self.assertEqual(self._counts(self.company), before)  # الأصلية كما هي
        self.assertEqual(self._counts(self.other), other_before)
        self.assertEqual(report["totals"]["sha256"], source_totals["sha256"])
        self.assertEqual(report["mismatches"], [])
        # المرفق نُسخ إلى التخزين وربط بالصف الجديد.
        restored_attachment = Attachment.objects.filter(company=restored).first()
        self.assertTrue(restored_attachment.file.storage.exists(restored_attachment.file.name))
        self.assertEqual(restored_attachment.file.read(), b"\xd8\xa7\xd9\x84\xd8\xa3\xd9\x88\xd9\x84\xd9\x89")
        # مستخدم مسترجع: كلمة مرور معطّلة، لا صلاحيات نظام.
        restored_user = User.objects.filter(company=restored).first()
        self.assertFalse(restored_user.has_usable_password())
        self.assertFalse(restored_user.is_superuser)

    def test_corrupt_package_rejected_before_any_write(self):
        export_company(self.company, self.path, password=PASSWORD)
        with open_zip(self.path) as archive:
            names = archive.namelist()
            data = {name: archive.read(name) for name in names}
        payload = data["data/partners.Customer.jsonl"]
        data["data/partners.Customer.jsonl"] = payload.replace(b'"name":', b'"name": ', 1)
        with zipfile.ZipFile(self.path, "w") as archive:
            for name, payload in data.items():
                archive.writestr(name, payload)

        companies_before = Company.objects.count()
        with self.assertRaises(CompanyBackupError):
            restore_company(self.path, target="new", password=PASSWORD)
        self.assertEqual(Company.objects.count(), companies_before)

    def test_rollback_when_verification_fails(self):
        export_company(self.company, self.path, password=PASSWORD)
        companies_before = Company.objects.count()
        with patch.object(company_restore, "_verify", side_effect=CompanyBackupError("فشل تحقق متعمد")):
            with self.assertRaises(CompanyBackupError):
                restore_company(self.path, target="new", password=PASSWORD)
        self.assertEqual(Company.objects.count(), companies_before)

    def test_replace_requires_confirmation_code(self):
        export_company(self.company, self.path, password=PASSWORD)
        with self.assertRaises(CompanyBackupError):
            restore_company(self.path, target=self.other.pk, replace=True, confirm="00000000", password=PASSWORD)

    def test_replace_without_force_blocked_on_posted_entries(self):
        export_company(self.company, self.path, password=PASSWORD)
        code = confirmation_code(self.path, self.other.pk, password=PASSWORD)
        with self.assertRaises(CompanyBackupError):
            restore_company(self.path, target=self.other.pk, replace=True, confirm=code, password=PASSWORD)

    def test_replace_with_code_and_force(self):
        export_company(self.company, self.path, password=PASSWORD)
        code = confirmation_code(self.path, self.other.pk, password=PASSWORD)
        other_before = self._counts(self.other)
        report = restore_company(
            self.path, target=self.other.pk, replace=True, confirm=code, force_posted=True, password=PASSWORD
        )
        self.assertEqual(report["company_id"], self.other.pk)
        self.assertEqual(self._counts(self.other), other_before)
        self.assertEqual(Customer.objects.filter(company=self.other).count(), 1)
        self.assertEqual(Customer.objects.filter(company=self.other).first().name, "عميل الأولى")

    def test_dry_run_writes_nothing(self):
        export_company(self.company, self.path, password=PASSWORD)
        companies_before = Company.objects.count()
        report = restore_company(self.path, target="new", dry_run=True, password=PASSWORD)
        self.assertTrue(report["dry_run"])
        self.assertEqual(Company.objects.count(), companies_before)


class CompanyBackupAPITests(TransactionTestCase):
    def setUp(self):
        self.company, self.branch, self.admin = make_company()
        _add_data(self.company, self.branch, self.admin, "الأولى")
        self.tmp = Path(tempfile.mkdtemp(prefix="company-backup-api-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.override = override_settings(BACKUP_DIR=str(self.tmp))
        self.override.enable()
        self.addCleanup(self.override.disable)
        self.client = APIClient()
        self.client.force_authenticate(self.admin)

    def test_backup_now_creates_record_and_downloads(self):
        response = self.client.post("/api/backup/company-backups/", {}, format="json")
        self.assertEqual(response.status_code, 201, response.data)
        record = CompanyBackup.objects.get(pk=response.data["id"])
        self.assertTrue((self.tmp / "companies" / f"c{self.company.pk}" / record.filename).exists())
        download = self.client.get(f"/api/backup/company-backups/{record.pk}/download/")
        self.assertEqual(download.status_code, 200)

    def test_list_shows_previous_backups(self):
        self.client.post("/api/backup/company-backups/", {}, format="json")
        response = self.client.get("/api/backup/company-backups/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.data["results"]), 1)
        self.assertIn("size_display", response.data["results"][0])

    def test_restore_from_saved_backup_creates_new_company(self):
        created = self.client.post("/api/backup/company-backups/", {}, format="json")
        # كلمة السر تُولَّد عند التصدير وتُعرض مرة واحدة في الرد.
        one_time = created.data.get("one_time_password")
        self.assertTrue(one_time, "التصدير من الواجهة يجب أن يعرض كلمة السر مرة واحدة")
        self.assertIn("قناة منفصلة", created.data.get("password_notice", ""))
        response = self.client.post(
            f"/api/backup/company-backups/{created.data['id']}/restore/", {"password": one_time}, format="json"
        )
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(Company.objects.count(), 2)
        self.assertEqual(Customer.objects.filter(company_id=response.data["company_id"]).count(), 1)

    def test_branch_limited_role_cannot_use_company_backups(self):
        seed_default_roles(self.company)
        limited = User.objects.create_user(
            username="limited-backup",
            password="pass1234",
            role=User.Role.ACCOUNTANT,
            company=self.company,
            branch=self.branch,
        )
        role = Role.objects.get(company=self.company, code="accountant")
        assign_role(limited, role, self.company, self.branch)
        client = APIClient()
        client.force_authenticate(limited)
        response = client.post("/api/backup/company-backups/", {}, format="json")
        self.assertEqual(response.status_code, 403)


class CompanyBackupRestoreAuthorizationTests(TransactionTestCase):
    """الاسترجاع من الواجهة: شركة جديدة فقط، ونسخة شركتك وحدها."""

    def setUp(self):
        self.company, self.branch, self.admin = make_company()
        _add_data(self.company, self.branch, self.admin, "الأولى")
        self.other, self.other_branch, self.other_admin = make_second_company("other")
        _add_data(self.other, self.other_branch, self.other_admin, "الثانية")
        self.tmp = Path(tempfile.mkdtemp(prefix="company-backup-auth-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        override = override_settings(BACKUP_DIR=str(self.tmp))
        override.enable()
        self.addCleanup(override.disable)
        self.path = self.tmp / "other.zip.enc"
        export_company(self.other, self.path, password=PASSWORD)
        self.client = APIClient()
        self.client.force_authenticate(self.admin)

    def _saved_backup(self):
        created = self.client.post("/api/backup/company-backups/", {}, format="json")
        self.assertEqual(created.status_code, 201, created.data)
        return created.data["id"]

    def test_api_restore_cannot_target_another_company(self):
        backup_id = self._saved_backup()
        companies_before = Company.objects.count()
        response = self.client.post(
            f"/api/backup/company-backups/{backup_id}/restore/",
            {"target": str(self.other.pk), "replace": "true"},
            format="json",
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(Company.objects.count(), companies_before)

    def test_api_restore_rejects_replace_flag(self):
        backup_id = self._saved_backup()
        response = self.client.post(
            f"/api/backup/company-backups/{backup_id}/restore/",
            {"replace": "true"},
            format="json",
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("سطر الأوامر", response.data["detail"])

    def test_upload_restore_is_superuser_only(self):
        """رفع ZIP من برّه للمشرف العام وحده — الملف لا يثبت مصدره."""
        companies_before = Company.objects.count()
        response = self.client.post(
            "/api/backup/company-backups/upload-restore/",
            {"file": open(self.path, "rb"), "password": PASSWORD},
            format="multipart",
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(Company.objects.count(), companies_before)

    def test_upload_restore_works_for_superuser(self):
        admin = User.objects.create_superuser(username="root-backup", password="pass1234", company=self.company)
        client = APIClient()
        client.force_authenticate(admin)
        response = client.post(
            "/api/backup/company-backups/upload-restore/",
            {"file": open(self.path, "rb"), "password": PASSWORD},
            format="multipart",
        )
        self.assertEqual(response.status_code, 201, response.data)
        self.assertIn("مستعادة", response.data["company"])
