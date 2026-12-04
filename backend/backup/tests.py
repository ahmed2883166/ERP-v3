"""اختبارات النسخ الاحتياطي والاستعادة والتصفير.

القاعدة: الاستعادة والتصفير لا تعملان أبدًا على قاعدة اختبار من الواجهة
(حارس)، لذلك تُختبر آليتهما على مستوى الخدمة مباشرة، وتُختبر الواجهة
على رفضها في بيئة الاختبار وعلى رفض غير المدير.
"""
import os
import tempfile
from pathlib import Path

import psycopg
from django.test import TestCase, TransactionTestCase
from rest_framework.test import APIClient

from backup.models import ResetRequest
from backup.services import (
    BackupError,
    backup_dir,
    confirm_reset,
    db_settings,
    perform_wipe,
    request_reset,
    restore_to_database,
    run_pg_dump,
    validate_backup,
)
from core.models import Company, User
from permissions.services import assign_role, seed_default_roles
from retail.models import Product
from retail.tests import make_company

# كلمة سر المدير في هذه الاختبارات — تُضبط صراحةً في setUp حتى لا تعتمد
# على كلمة السر الداخلية لدالة make_company المساعِدة.
ADMIN_PASSWORD = "ResetPass123"
SCRATCH_DB = "erp_v3_restore_check"


def _scratch_conn(dbname):
    s = db_settings()
    return psycopg.connect(
        dbname=dbname, user=s["USER"], password=s["PASSWORD"],
        host=s["HOST"], port=int(s["PORT"]), autocommit=True,
    )


def _drop_scratch():
    try:
        with _scratch_conn("postgres") as conn:
            conn.execute(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                "WHERE datname = %s AND pid <> pg_backend_pid()",
                (SCRATCH_DB,),
            )
            conn.execute('DROP DATABASE IF EXISTS "%s"' % SCRATCH_DB)
    except Exception:
        pass


class BackupTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.user.set_password(ADMIN_PASSWORD)
        self.user.save(update_fields=["password"])
        roles = seed_default_roles(self.company)
        self.viewer = User.objects.create_user(
            username="viewer", password="viewer123",
            role=User.Role.VIEWER, company=self.company, branch=self.branch,
        )
        assign_role(self.viewer, roles["viewer"], self.company, self.branch)
        self.product = Product.objects.create(
            company=self.company, name="صنف أ", sku="A1",
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def tearDown(self):
        _drop_scratch()

    # -- حالة التحميل والصلاحيات -------------------------------------------

    def test_status_admin_ok_viewer_limited(self):
        resp = self.client.get("/api/backup/status/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["database"], db_settings()["NAME"])
        self.assertTrue(resp.data["pg_tools"]["pg_dump"])
        # المشاهد يرى الحالة دون قائمة النسخ التلقائية (ملفات كاملة).
        self.client.force_authenticate(user=self.viewer)
        resp = self.client.get("/api/backup/status/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["auto_backups"], [])

    def test_download_is_real_pg_dump(self):
        resp = self.client.get("/api/backup/download/")
        self.assertEqual(resp.status_code, 200)
        body = b"".join(resp.streaming_content)
        self.assertTrue(body.startswith(b"PGDMP"), body[:20])
        self.assertIn(".dump", resp["Content-Disposition"])

    def test_auto_download_forbidden_for_non_admin(self):
        data = request_reset(self.user)
        filename = data["backup"]["filename"]
        try:
            self.client.force_authenticate(user=self.viewer)
            resp = self.client.get(f"/api/backup/auto/{filename}/")
            self.assertEqual(resp.status_code, 403, resp.content)
        finally:
            (backup_dir() / filename).unlink(missing_ok=True)

    def test_download_forbidden_for_non_admin(self):
        self.client.force_authenticate(user=self.viewer)
        resp = self.client.get("/api/backup/download/")
        self.assertEqual(resp.status_code, 403, resp.content)

    # -- التحقق من ملف النسخة ----------------------------------------------

    def _make_dump(self):
        tmp = Path(tempfile.gettempdir()) / "erp-v3-test-backup.dump"
        run_pg_dump(tmp)
        self.addCleanup(lambda: tmp.unlink(missing_ok=True))
        return tmp

    def test_validate_backup_accepts_own_dump(self):
        tmp = self._make_dump()
        ok, reason = validate_backup(tmp)
        self.assertTrue(ok, reason)

    def test_validate_backup_rejects_garbage_and_empty(self):
        garbage = Path(tempfile.gettempdir()) / "erp-v3-garbage.dump"
        garbage.write_bytes(b"not a backup at all")
        self.addCleanup(lambda: garbage.unlink(missing_ok=True))
        ok, reason = validate_backup(garbage)
        self.assertFalse(ok)
        self.assertIn("pg_dump", reason)
        empty = Path(tempfile.gettempdir()) / "erp-v3-empty.dump"
        empty.write_bytes(b"")
        self.addCleanup(lambda: empty.unlink(missing_ok=True))
        ok, _ = validate_backup(empty)
        self.assertFalse(ok)

    def test_validate_backup_rejects_plain_sql_dump(self):
        plain = Path(tempfile.gettempdir()) / "erp-v3-plain.dump"
        plain.write_text("-- plain SQL dump\nSELECT 1;\n")
        self.addCleanup(lambda: plain.unlink(missing_ok=True))
        ok, _ = validate_backup(plain)
        self.assertFalse(ok)

    def test_restore_to_scratch_refuses_bad_file(self):
        garbage = Path(tempfile.gettempdir()) / "erp-v3-garbage2.dump"
        garbage.write_bytes(b"garbage")
        self.addCleanup(lambda: garbage.unlink(missing_ok=True))
        with self.assertRaises(BackupError):
            restore_to_database(garbage, SCRATCH_DB)
        # القاعدة المؤقتة لا تبقى بعد الفشل.
        with _scratch_conn("postgres") as conn:
            exists = conn.execute(
                "SELECT count(*) FROM pg_database WHERE datname = %s",
                (SCRATCH_DB,),
            ).fetchone()[0]
        self.assertEqual(exists, 0)

    def test_restore_endpoint_refuses_in_tests(self):
        tmp = self._make_dump()
        with open(tmp, "rb") as f:
            resp = self.client.post(
                "/api/backup/restore/", {"file": f}, format="multipart",
            )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("الاختبارات", resp.data["detail"])

    def test_restore_endpoint_refuses_non_admin(self):
        self.client.force_authenticate(user=self.viewer)
        resp = self.client.post(
            "/api/backup/restore/", {"file": b"garbage"}, format="multipart",
        )
        self.assertEqual(resp.status_code, 403, resp.content)

    # -- طلب التصفير: نسخة تلقائية أولًا -----------------------------------

    def test_reset_request_creates_backup_first(self):
        data = request_reset(self.user)
        self.assertIn("token", data)
        self.assertEqual(data["company_name"], "شركة الاختبار")
        backup = data["backup"]
        path = backup_dir() / backup["filename"]
        try:
            self.assertTrue(path.exists())
            self.assertTrue(path.read_bytes().startswith(b"PGDMP"))
            self.assertEqual(path.stat().st_size, backup["size"])
            self.assertTrue(ResetRequest.objects.filter(
                user=self.user, company_name="شركة الاختبار",
            ).exists())
        finally:
            path.unlink(missing_ok=True)

    # -- تأكيد التصفير: الرمز + كلمة السر + اسم الشركة ----------------------

    def _request(self):
        data = request_reset(self.user)
        path = backup_dir() / data["backup"]["filename"]
        self.addCleanup(lambda: path.unlink(missing_ok=True))
        return data

    def test_reset_wrong_token_refused(self):
        self._request()
        with self.assertRaises(BackupError):
            confirm_reset(self.user, "bad-token", ADMIN_PASSWORD, "شركة الاختبار")
        self.assertEqual(Company.objects.count(), 1)

    def test_reset_wrong_password_refused(self):
        data = self._request()
        with self.assertRaises(BackupError) as ctx:
            confirm_reset(
                self.user, data["token"], "wrong-password", "شركة الاختبار",
            )
        self.assertIn("كلمة سر", str(ctx.exception))
        self.assertEqual(Company.objects.count(), 1)

    def test_reset_wrong_company_name_refused(self):
        data = self._request()
        with self.assertRaises(BackupError):
            confirm_reset(
                self.user, data["token"], ADMIN_PASSWORD, "شركة أخرى",
            )
        self.assertEqual(Company.objects.count(), 1)

    def test_reset_without_request_refused(self):
        # بلا طلب رمز أصلًا — لا يوجد رمز صالح.
        with self.assertRaises(BackupError):
            confirm_reset(self.user, "no-such-token", ADMIN_PASSWORD, "شركة الاختبار")
        self.assertEqual(Company.objects.count(), 1)

    def test_reset_success_wipes_business_keeps_admin(self):
        other = Company.objects.create(
            name="شركة ثانية",
            currency=self.company.currency,
        )
        data = self._request()
        summary = confirm_reset(
            self.user, data["token"], ADMIN_PASSWORD, "شركة الاختبار",
        )
        self.assertEqual(Company.objects.count(), 0)
        self.assertEqual(Product.objects.count(), 0)
        self.assertGreater(summary["total_deleted"], 0)
        self.assertEqual(summary["remaining"], {})
        # المدير باقٍ بحسابه، بلا شركة — يستطيع الدخول وإنشاء شركة جديدة.
        admin = User.objects.get(username="admin")
        self.assertIsNone(admin.company)
        self.assertTrue(admin.check_password(ADMIN_PASSWORD))
        self.assertTrue(User.objects.filter(username="viewer").exists())
        # الرمز استُخدم، والنسخة التلقائية ما زالت على القرص.
        req = ResetRequest.objects.get(user=self.user)
        self.assertIsNotNone(req.used_at)
        self.assertTrue((backup_dir() / data["backup"]["filename"]).exists())

    def test_reset_endpoints_refuse_in_tests(self):
        resp = self.client.post("/api/backup/reset/request/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("الاختبارات", resp.data["detail"])
        resp = self.client.post("/api/backup/reset/confirm/", {
            "token": "x", "password": "y", "confirmation": "z",
        }, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_reset_endpoints_refuse_non_admin(self):
        self.client.force_authenticate(user=self.viewer)
        resp = self.client.post("/api/backup/reset/request/", {}, format="json")
        self.assertEqual(resp.status_code, 403, resp.content)
        resp = self.client.post("/api/backup/reset/confirm/", {
            "token": "x", "password": "y", "confirmation": "z",
        }, format="json")
        self.assertEqual(resp.status_code, 403, resp.content)

    # -- المسح المباشر (وحدة perform_wipe) ----------------------------------

    def test_perform_wipe_keeps_system_tables(self):
        summary = perform_wipe()
        self.assertEqual(Company.objects.count(), 0)
        self.assertEqual(Product.objects.count(), 0)
        self.assertTrue(User.objects.filter(username="admin").exists())
        self.assertGreater(summary["total_deleted"], 0)


class BackupRestoreDataTests(TransactionTestCase):
    """الاستعادة في قاعدة مؤقتة — تحتاج TransactionTestCase لأن pg_dump
    (اتصال منفصل) لا يرى بيانات معاملة TestCase غير المثبَّتة."""

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.product = Product.objects.create(
            company=self.company, name="صنف أ", sku="A1",
        )

    def tearDown(self):
        _drop_scratch()

    def test_restore_to_scratch_database(self):
        tmp = Path(tempfile.gettempdir()) / "erp-v3-test-backup.dump"
        try:
            run_pg_dump(tmp)
            restore_to_database(tmp, SCRATCH_DB)
            with _scratch_conn(SCRATCH_DB) as conn:
                companies = conn.execute(
                    "SELECT count(*) FROM core_company"
                ).fetchone()[0]
                self.assertEqual(companies, 1)
                name = conn.execute(
                    "SELECT name FROM core_company"
                ).fetchone()[0]
                self.assertEqual(name, "شركة الاختبار")
                products = conn.execute(
                    "SELECT count(*) FROM retail_product"
                ).fetchone()[0]
                self.assertEqual(products, 1)
        finally:
            tmp.unlink(missing_ok=True)
