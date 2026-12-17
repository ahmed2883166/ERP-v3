"""بندا ٧ و١١: حد الأنشطة كان fail-open بلا ترخيص، وحد الفروع/المستخدمين
كان عدًّا ثم إنشاءً بلا قفل (طلبان متوازيان يتجاوزان الحد).
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext

from core import entitlements
from core.tests_branch_scoping import make_company
from core.tests_license_entitlements import _claims, _new_keypair, _sign


class ActivityLimitTests(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.private, cls.public_pem = _new_keypair()

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.license_path = Path(self._tmp.name) / "license" / "license.json"
        self._patch = override_settings(TESTING=False, LICENSE_ENFORCEMENT=True, LICENSE_FILE=str(self.license_path))
        self._patch.enable()
        self._pem = entitlements.PUBLIC_KEY_PEM
        entitlements.PUBLIC_KEY_PEM = self.public_pem

    def tearDown(self):
        entitlements.PUBLIC_KEY_PEM = self._pem
        self._patch.disable()
        self._tmp.cleanup()

    def _write_license(self, **extra):
        self.license_path.parent.mkdir(parents=True, exist_ok=True)
        self.license_path.write_text(_sign(self.private, _claims(**extra)), encoding="utf-8")

    def test_activity_without_license_is_refused(self):
        # كان fail-open: بلا ترخيص سليم لا حد أنشطة فيُفعّل أي نشاط.
        with self.assertRaises(entitlements.EntitlementError) as caught:
            entitlements.assert_activity_allowed("retail")
        self.assertIn("ترخيص", str(caught.exception))

    def test_activity_outside_license_is_refused_and_inside_passes(self):
        self._write_license(activities="retail")
        entitlements.assert_activity_allowed("retail")
        with self.assertRaises(entitlements.EntitlementError):
            entitlements.assert_activity_allowed("logistics")


class LicenseLimitLockTests(TestCase):
    def test_limit_lock_locks_the_company_row(self):
        company, _branch, _user = make_company()
        with CaptureQueriesContext(connection) as ctx:
            with entitlements.limit_lock(company):
                pass
        self.assertTrue(
            any("FOR UPDATE" in query["sql"].upper() for query in ctx.captured_queries),
            [query["sql"] for query in ctx.captured_queries],
        )
