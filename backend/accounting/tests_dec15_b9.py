"""مراجعة 15/12 — B9: بيان قيد أطول من 500 حرف.

كان يصل للقاعدة فيرد خطأ 500 بدل 400، وقيد العكس يضم بيان الأصل
فيتجاوز الحد كذلك.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import JournalEntry
from accounting.services import get_account, post_journal, reverse_journal
from modules.tests import make_company


class JournalDescriptionLengthTests(TestCase):
    def setUp(self):
        self.company, self.admin = make_company()
        self.branch = self.company.branches.filter(is_main=True).first()
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)

    def _lines(self):
        return [
            {"account": get_account(self.company, "6100"), "debit": Decimal("10"), "credit": Decimal("0")},
            {"account": get_account(self.company, "1000"), "debit": Decimal("0"), "credit": Decimal("10")},
        ]

    def test_manual_entry_with_too_long_description_is_400(self):
        response = self.client.post(
            "/api/accounting/journals/",
            {
                "company": self.company.pk,
                "entry_date": str(datetime.date.today()),
                "description": "ط" * 501,
                "lines": [
                    {"account": get_account(self.company, "6100").pk, "debit": "10", "credit": "0"},
                    {"account": get_account(self.company, "1000").pk, "debit": "0", "credit": "10"},
                ],
            },
            format="json",
            HTTP_X_CONFIRM_NEGATIVE_TREASURY="true",
        )
        self.assertEqual(response.status_code, 400, response.data)

    def test_reversing_entry_with_long_description_does_not_crash(self):
        entry = post_journal(
            company=self.company,
            entry_date=datetime.date.today(),
            description="ب" * 500,
            lines=self._lines(),
            created_by=self.admin,
            confirm_negative_treasury=True,
            check_negative_treasury=False,
        )
        reversal = reverse_journal(entry, created_by=self.admin)
        self.assertEqual(len(reversal.description), 500)
        self.assertEqual(reversal.status, JournalEntry.Status.POSTED)
