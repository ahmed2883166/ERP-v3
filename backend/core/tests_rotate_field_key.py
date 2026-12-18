"""أمر تدوير مفتاح تشفير الحقول: يفكّ بالقديم ويعيد التشفير بالجديد.

بند تدقيق ١٨/١٢/٢٠٢٦ (ب): مفتاح الحقول لم يكن له أي مسار تدوير — تغييره
يترك الرقم القومي والحساب البنكي غير قابلين للفك، وضياعه فقدان دائم.
"""

from cryptography.fernet import Fernet
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.test import TestCase, override_settings

from core.fields import ENCRYPTED_PREFIX
from hr.tests_leftovers import make_employee
from retail.tests import make_company

KEY_OLD = Fernet.generate_key().decode()
KEY_NEW = Fernet.generate_key().decode()
# مفتاح Fernet قد يبدأ بـ"-" (احتمال 1/64 لكل حرف base64url)، فيقرأه argparse
# كخيار ويُسقط الاختبار عشوائيًا: "argument --new-key: expected one argument".
# الصيغة --new-key=القيمة تحمل أي قيمة مهما بدأت.


def _raw(model, pk, column="national_id"):
    with connection.cursor() as cursor:
        cursor.execute(f'SELECT "{column}" FROM {model._meta.db_table} WHERE id=%s', [pk])  # noqa: S608
        return cursor.fetchone()[0]


@override_settings(FIELD_ENCRYPTION_KEY=KEY_OLD, FIELD_ENCRYPTION_KEY_PREVIOUS="")
class RotateFieldKeyTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()

    def setUp(self):
        self.employee = make_employee(
            self.company, self.branch, national_id="29901011234567", bank_account="EG123456789"
        )

    def test_dry_run_changes_nothing(self):
        before = _raw(type(self.employee), self.employee.pk)
        call_command("rotate_field_encryption_key", f"--new-key={KEY_NEW}", stdout=open("/dev/null", "w"))
        self.assertEqual(_raw(type(self.employee), self.employee.pk), before)
        # والمفتاح القديم لا يزال يفكّها.
        self.assertEqual(Fernet(KEY_OLD.encode()).decrypt(before[len(ENCRYPTED_PREFIX) :].encode()), b"29901011234567")

    def test_apply_reencrypts_every_value_with_the_new_key(self):
        call_command("rotate_field_encryption_key", f"--new-key={KEY_NEW}", "--apply", stdout=open("/dev/null", "w"))
        model = type(self.employee)
        for column, expected in (("national_id", b"29901011234567"), ("bank_account", b"EG123456789")):
            stored = _raw(model, self.employee.pk, column)
            self.assertTrue(stored.startswith(ENCRYPTED_PREFIX))
            payload = stored[len(ENCRYPTED_PREFIX) :].encode()
            self.assertEqual(Fernet(KEY_NEW.encode()).decrypt(payload), expected)
            with self.assertRaises(Exception):
                Fernet(KEY_OLD.encode()).decrypt(payload)
        # والقراءة بعد التدوير بالمفتاح الجديد تعمل عادي.
        with override_settings(FIELD_ENCRYPTION_KEY=KEY_NEW):
            self.employee.refresh_from_db()
            self.assertEqual(self.employee.national_id, "29901011234567")

    def test_apply_refuses_an_unpersisted_generated_key(self):
        before = _raw(type(self.employee), self.employee.pk)
        with self.assertRaises(CommandError):
            call_command("rotate_field_encryption_key", "--apply", stdout=open("/dev/null", "w"))
        self.assertEqual(_raw(type(self.employee), self.employee.pk), before)

    @override_settings(FIELD_ENCRYPTION_KEY=KEY_NEW, FIELD_ENCRYPTION_KEY_PREVIOUS=KEY_OLD)
    def test_previous_key_keeps_reads_working_mid_rotation(self):
        """قبل التدوير: البيانات بالقديم، والتشغيل بالجديد، والقراءة تعمل بالمفتاح السابق."""
        self.employee.refresh_from_db()
        self.assertEqual(self.employee.national_id, "29901011234567")
        self.assertEqual(self.employee.bank_account, "EG123456789")
