"""fixes29 wave6 — integrations: حذف إقرار زكاة معتمد/مسدد مرفوض، وإقرار واحد
لكل فترة لكل شركة."""

import datetime
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.test import TestCase
from rest_framework.test import APIClient

from integrations.models import ZakatReturn
from integrations.tests import make_company

ZAKAT_URL = "/api/integrations/zakat-returns/"


class ZakatDeleteAndPeriodTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user, self.approver = make_company(country="SA", currency="SAR")
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _create(self, start="2026-01-01", end="2026-12-31", status=None):
        body = {
            "period_start": start,
            "period_end": end,
            "equity": "1000000",
            "long_term_liabilities": "0",
            "provisions": "0",
            "fixed_assets": "0",
            "long_term_investments": "0",
            "adjustments": "0",
        }
        resp = self.client.post(ZAKAT_URL, body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        if status is not None:
            ZakatReturn.objects.filter(pk=resp.data["id"]).update(status=status)
        return resp.data

    def test_deleting_a_draft_return_is_allowed(self):
        data = self._create()
        resp = self.client.delete(f"{ZAKAT_URL}{data['id']}/")
        self.assertEqual(resp.status_code, 204, resp.content)
        self.assertFalse(ZakatReturn.objects.filter(pk=data["id"]).exists())

    def test_deleting_an_approved_return_is_refused(self):
        data = self._create(status=ZakatReturn.Status.APPROVED)
        resp = self.client.delete(f"{ZAKAT_URL}{data['id']}/")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertTrue(ZakatReturn.objects.filter(pk=data["id"]).exists())

    def test_deleting_a_paid_return_is_refused(self):
        data = self._create(status=ZakatReturn.Status.PAID)
        resp = self.client.delete(f"{ZAKAT_URL}{data['id']}/")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertTrue(ZakatReturn.objects.filter(pk=data["id"]).exists())

    def test_second_return_for_the_same_period_is_400(self):
        self._create()
        resp = self.client.post(
            ZAKAT_URL,
            {
                "period_start": "2026-01-01",
                "period_end": "2026-12-31",
                "equity": "500000",
                "long_term_liabilities": "0",
                "provisions": "0",
                "fixed_assets": "0",
                "long_term_investments": "0",
                "adjustments": "0",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("period_start", resp.json())
        self.assertEqual(
            ZakatReturn.objects.filter(company=self.company, period_start=datetime.date(2026, 1, 1)).count(), 1
        )

    def test_database_rejects_a_duplicate_period(self):
        self._create()
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                ZakatReturn.objects.create(
                    company=self.company,
                    period_start=datetime.date(2026, 1, 1),
                    period_end=datetime.date(2026, 12, 31),
                    equity=Decimal("1000"),
                )
