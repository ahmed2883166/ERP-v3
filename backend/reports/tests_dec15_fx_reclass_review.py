"""مراجعة قيود إعادة تصنيف فروق العملة القديمة — قراءة فقط."""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_or_create_account, post_journal
from currency.tests import make_company
from reports.services import fx_reclass_review


class FxReclassReviewTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.today = datetime.date.today()

    def _entry(self, amount, source_id):
        return post_journal(
            company=self.company,
            entry_date=self.today,
            description="تحقق فروق عملة غير محققة — قديم",
            lines=[
                {"account": get_or_create_account(self.company, "4720"), "debit": Decimal(amount)},
                {"account": get_or_create_account(self.company, "4710"), "credit": Decimal(amount)},
            ],
            source_type="fx_unrealized_reclass",
            source_id=source_id,
        )

    def test_lists_only_unlinked_reclassifications_without_changing_anything(self):
        legacy = self._entry("300", "")
        linked = self._entry("200", "999")
        payload = fx_reclass_review(self.company, self.today, self.today)
        self.assertEqual(payload["count"], 1)
        self.assertEqual([row["entry_id"] for row in payload["rows"]], [legacy.pk])
        self.assertEqual(payload["rows"][0]["unrealized_side"], "300.00")
        self.assertEqual(payload["total_unrealized_side"], "300.00")
        self.assertTrue(payload["read_only"])
        legacy.refresh_from_db()
        linked.refresh_from_db()
        # لا عكس ولا تغيير: القيدان كما هما.
        self.assertEqual(legacy.status, "POSTED")
        self.assertEqual(linked.status, "POSTED")
        self.assertEqual(linked.source_id, "999")

    def test_endpoint_is_read_only(self):
        self._entry("300", "")
        resp = self.client.get(f"/api/reports/fx-reclass-review/?date_from={self.today}&date_to={self.today}")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["count"], 1)
        self.assertTrue(resp.data["read_only"])
