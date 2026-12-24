"""الاستعادة المتزامنة: قفل عام واحد وأسماء قواعد فريدة.

بند مراجعة ١٨/١٢/٢٠٢٦: `confirm_restore` كان يقفل سجل طلب الاستعادة نفسه
فقط، و`_perform_restore_plain` يبني اسم قاعدة الاستعادة واسم قاعدة الرجوع
من توقيت بدقة الثانية (`target_restore_TIMESTAMP` و`target_prev_TIMESTAMP`)،
ولا قفل عام في المسار. طلبان في الثانية نفسها يبنيان الاسم نفسه فيتصادمان
على القاعدة المؤقتة أو على اسم قاعدة الرجوع — خطر على تبديل قاعدة البيانات
كلها حتى لو كان كل ملف نسخة سليمًا.

الإصلاح: قفل استشاري عام (pg_try_advisory_lock) على اتصال صيانة مستقل حول
الاستعادة كلها، وأسماء قواعد تحمل معرّف الشركة وجزءًا عشوائيًا بدل التوقيت.
"""

import threading
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from django.db import connection
from django.test import SimpleTestCase, TransactionTestCase

from backup import services
from backup.services import BackupError
from retail.tests import make_company
import os
import tempfile

COMPANY_ID = 7


@contextmanager
def _plain(path):
    """بديل plain_backup: ملف جاهز بلا فك تشفير حقيقي."""
    yield Path(path), False


def _fake_result(restored_from):
    return {
        "database": "erp_v3",
        "previous_database": "erp_v3_prev_c7_0123456789abcdef",
        "restored_from": restored_from,
    }


def _tmp_path(name):
    """مسار فريد لكل عملية اختبار: التشغيل المتوازي لا يتصادم على نفس ملف."""
    folder = Path(tempfile.gettempdir()) / f"erp-tests-{os.getpid()}"
    folder.mkdir(parents=True, exist_ok=True)
    return str(folder / name)


class RestoreDatabaseNameTests(SimpleTestCase):
    """أسماء القواعد المؤقتة والرجوع: معرّف الشركة + جزء عشوائي، لا توقيت."""

    def test_names_are_unique_within_the_same_second(self):
        # كل الأسماء تُبنى في اللحظة نفسها — لو عاد الاسم للتوقيت بالثانية
        # لتكرر الاسم نفسه هنا.
        names = {services._restore_db_name("erp_v3", "restore", company_id=COMPANY_ID) for _ in range(200)}
        self.assertEqual(len(names), 200)

    def test_name_carries_company_id_and_target(self):
        self.assertTrue(
            services._restore_db_name("erp_v3", "restore", company_id=COMPANY_ID).startswith("erp_v3_restore_c7_")
        )
        self.assertTrue(
            services._restore_db_name("erp_v3", "prev", company_id=COMPANY_ID).startswith("erp_v3_prev_c7_")
        )

    def test_restore_without_company_is_tagged_as_system(self):
        self.assertTrue(services._restore_db_name("erp_v3", "restore").startswith("erp_v3_restore_sys_"))

    def test_restore_and_previous_names_never_match(self):
        for _ in range(50):
            self.assertNotEqual(
                services._restore_db_name("erp_v3", "restore", company_id=COMPANY_ID),
                services._restore_db_name("erp_v3", "prev", company_id=COMPANY_ID),
            )

    def test_long_target_is_cut_to_postgres_limit(self):
        name = services._restore_db_name("d" * 80, "restore", company_id=COMPANY_ID)
        self.assertLessEqual(len(name.encode("utf-8")), services.DB_NAME_MAX_BYTES)
        self.assertIn("restore_c7_", name)

    def test_perform_restore_uses_two_distinct_names(self):
        """المسار الحقيقي يبني اسمين مختلفين للقاعدة المؤقتة والرجوع."""
        seen = {}

        def fake_swap(target, tmp_db, prev_db):
            seen.update(target=target, tmp_db=tmp_db, prev_db=prev_db)

        def fake_restore(path, target_db, *, allow_plaintext=False):
            seen["restored_into"] = target_db

        with (
            patch.object(services, "validate_backup", return_value=(True, "")),
            patch.object(services, "_restore_plain_to_database", side_effect=fake_restore),
            patch.object(services, "_swap_databases", side_effect=fake_swap),
            patch.object(services, "_prune_previous_databases"),
            patch.object(services, "db_settings", return_value={"NAME": "erp_v3"}),
        ):
            services._perform_restore_plain(Path(_tmp_path("plain.dump")), "b.dump", company_id=COMPANY_ID)

        self.assertEqual(seen["restored_into"], seen["tmp_db"])
        self.assertTrue(seen["tmp_db"].startswith("erp_v3_restore_c7_"))
        self.assertTrue(seen["prev_db"].startswith("erp_v3_prev_c7_"))
        self.assertNotEqual(seen["tmp_db"], seen["prev_db"])


class RestoreSerializationTests(TransactionTestCase):
    """استعادتان متزامنتان: الثانية تُرفض ولا تتصادم مع الأولى."""

    def setUp(self):
        self.company, self.branch, self.user = make_company()

    def test_second_restore_is_refused_while_the_first_runs(self):
        entered, release = threading.Event(), threading.Event()
        calls, errors = [], []

        def slow_restore(path, restored_from, *, company_id=None, allow_plaintext=False, bundle=None):
            calls.append(restored_from)
            entered.set()
            release.wait(15)
            return _fake_result(restored_from)

        def first_restore():
            try:
                with (
                    patch.object(services, "plain_backup", _plain),
                    patch.object(services, "_perform_restore_plain", side_effect=slow_restore),
                ):
                    services.perform_restore(Path(_tmp_path("first.dump")), actor=self.user)
            except Exception as exc:  # يُعرض في التأكيد أدناه
                errors.append(exc)
            finally:
                connection.close()

        worker = threading.Thread(target=first_restore)
        worker.start()
        try:
            self.assertTrue(entered.wait(15), "الاستعادة الأولى لم تبدأ")
            with (
                patch.object(services, "plain_backup", _plain),
                patch.object(services, "_perform_restore_plain", side_effect=slow_restore),
            ):
                with self.assertRaises(BackupError) as caught:
                    services.perform_restore(Path(_tmp_path("second.dump")), actor=self.user)
            self.assertEqual(str(caught.exception), services.RESTORE_BUSY_MESSAGE)
        finally:
            release.set()
            worker.join(15)
        self.assertEqual(errors, [])
        # استعادة واحدة فقط دخلت المسار — لا تصادم على أسماء القواعد.
        self.assertEqual(calls, ["first.dump"])

    def test_restore_runs_again_after_the_first_finishes(self):
        calls = []

        def fake_restore(path, restored_from, *, company_id=None, allow_plaintext=False, bundle=None):
            calls.append(restored_from)
            return _fake_result(restored_from)

        with (
            patch.object(services, "plain_backup", _plain),
            patch.object(services, "_perform_restore_plain", side_effect=fake_restore),
        ):
            services.perform_restore(Path(_tmp_path("one.dump")), actor=self.user)
            services.perform_restore(Path(_tmp_path("two.dump")), actor=self.user)
        self.assertEqual(calls, ["one.dump", "two.dump"])

    def test_lock_is_released_when_the_restore_fails(self):
        with (
            patch.object(services, "plain_backup", _plain),
            patch.object(services, "_perform_restore_plain", side_effect=BackupError("فشل مقصود")),
        ):
            with self.assertRaises(BackupError):
                services.perform_restore(Path(_tmp_path("bad.dump")), actor=self.user)
        # القفل لم يبق محتجزًا بعد الفشل.
        with services.restore_system_lock():
            pass

    def test_lock_survives_closing_the_django_connection_during_the_swap(self):
        """قفل الاستعادة على اتصال مستقل، لا على اتصال Django.

        مسار التبديل يغلق اتصال Django عمدًا قبل إعادة تسمية القواعد؛ لو كان
        القفل على ذلك الاتصال لانفكّ في أخطر لحظة. هنا: أثناء الاستعادة، وبعد
        إغلاق اتصال Django، محاولة استعادة ثانية تُرفض.
        """

        def restore_that_closes_the_connection(
            path, restored_from, *, company_id=None, allow_plaintext=False, bundle=None
        ):
            connection.close()
            with self.assertRaises(BackupError):
                with services.restore_system_lock():
                    pass
            return _fake_result(restored_from)

        with (
            patch.object(services, "plain_backup", _plain),
            patch.object(services, "_perform_restore_plain", side_effect=restore_that_closes_the_connection),
        ):
            result = services.perform_restore(Path(_tmp_path("swap.dump")), actor=self.user)
        self.assertEqual(result["restored_from"], "swap.dump")
        # وبعد انتهائها القفل تحرر.
        with services.restore_system_lock():
            pass
