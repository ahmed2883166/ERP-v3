"""بوابة البلد على واجهات الزكاة والفاتورة الإلكترونية.

الزكاة بند سعودي/خليجي: شركة مصر لا تراه في القوائم (اختبارات
core/tests_country_features) ولا يقبله السيرفر — وهذا ما نثبته هنا.
وجهة الفاتورة الإلكترونية تتبع البلد أيضًا: ETA لمصر وZATCA للسعودية.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from integrations.models import ZakatReturn
from integrations.services import approve_zakat
from integrations.tests import make_company

ZAKAT_URL = "/api/integrations/zakat-returns/"
SETTINGS_URL = "/api/integrations/settings/"


class EgyptZakatGateTests(TestCase):
    """شركة مصر: الزكاة مرفوضة على السيرفر لا مخفية في الواجهة فقط."""

    def setUp(self):
        self.company, self.branch, self.user, self.approver = make_company(country="EG", currency="EGP")
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def test_list_is_empty_not_an_error(self):
        # القوائم لا تفشل بسبب بلد الشركة: 200 بقائمة فاضية.
        resp = self.client.get(ZAKAT_URL)
        self.assertEqual(resp.status_code, 200, resp.content)
        rows = resp.data["results"] if isinstance(resp.data, dict) else resp.data
        self.assertEqual(list(rows), [])

    def test_create_is_rejected(self):
        resp = self.client.post(
            ZAKAT_URL,
            {
                "period_start": "2026-01-01",
                "period_end": "2026-12-31",
                "equity": "1000000",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertFalse(ZakatReturn.objects.filter(company=self.company).exists())

    def test_from_books_is_forbidden(self):
        resp = self.client.get(f"{ZAKAT_URL}from-books/", {"as_of": "2026-12-31"})
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertIn("الزكاة", str(resp.data["detail"]))

    def test_approving_a_legacy_return_is_rejected_by_the_service(self):
        # إقرار قديم أُنشئ قبل الحارس (أو من مسار داخلي): الاعتماد نفسه مرفوض.
        legacy = ZakatReturn.objects.create(
            company=self.company,
            period_start=datetime.date(2026, 1, 1),
            period_end=datetime.date(2026, 12, 31),
            equity=Decimal("1000000"),
            created_by=self.user,
        )
        with self.assertRaises(ValueError) as ctx:
            approve_zakat(legacy, user=self.approver)
        self.assertIn("الزكاة", str(ctx.exception))
        # وقراءته من الواجهة ممنوعة 403 (الكائن موجود لكنه ليس من بند بلدها).
        resp = self.client.get(f"{ZAKAT_URL}{legacy.pk}/")
        self.assertEqual(resp.status_code, 403, resp.content)

    def test_egypt_cannot_choose_zatca_authority(self):
        resp = self.client.patch(SETTINGS_URL, {"authority": "zatca"}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_egypt_can_choose_eta_authority(self):
        resp = self.client.patch(SETTINGS_URL, {"authority": "eta"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["authority"], "eta")


class SaudiZakatGateTests(TestCase):
    """شركة سعودية: الزكاة تعمل عاديًا، وجهة الفاتورة الإلكترونية ZATCA."""

    def setUp(self):
        self.company, self.branch, self.user, self.approver = make_company(country="SA", currency="SAR")
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def test_list_is_allowed(self):
        resp = self.client.get(ZAKAT_URL)
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_create_is_allowed(self):
        resp = self.client.post(
            ZAKAT_URL,
            {
                "period_start": "2026-01-01",
                "period_end": "2026-12-31",
                "equity": "1000000",
                "long_term_liabilities": "200000",
                "provisions": "50000",
                "fixed_assets": "300000",
                "long_term_investments": "100000",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertTrue(ZakatReturn.objects.filter(company=self.company).exists())

    def test_saudi_cannot_choose_eta_authority(self):
        resp = self.client.patch(SETTINGS_URL, {"authority": "eta"}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_saudi_can_choose_zatca_authority(self):
        resp = self.client.patch(SETTINGS_URL, {"authority": "zatca"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["authority"], "zatca")
