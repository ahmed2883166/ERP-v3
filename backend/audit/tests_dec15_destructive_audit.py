"""حذف حساب خزينة وحذف قيد يومية مسودة لهما حدث في سجل التدقيق.

الحذف كان يمر مباشرة على الصف: حساب الخزينة يختفي بلا أثر، ومسودة
القيد تُحذف متجاوزة تسجيل الحذف — سجل تدقيق بلا الحذف ليس شاملًا.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import JournalEntry
from accounting.services import get_account
from audit.models import AuditLog
from purchasing.tests import make_company
from treasury.models import TreasuryAccount


class DestructiveDeleteAuditTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def test_treasury_account_delete_is_logged(self):
        account = TreasuryAccount.objects.create(
            company=self.company,
            name="صندوق التدقيق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("0"),
        )
        resp = self.client.delete(f"/api/treasury/accounts/{account.pk}/")
        self.assertEqual(resp.status_code, 204, resp.content)
        log = AuditLog.objects.filter(
            resource_type="treasury_account", action="delete", object_id=str(account.pk)
        ).latest("id")
        self.assertEqual(log.user_id, self.user.pk)
        self.assertEqual(log.details["snapshot"]["name"], "صندوق التدقيق")
        self.assertEqual(log.details["snapshot"]["kind"], TreasuryAccount.Kind.CASH)

    def test_draft_journal_delete_is_logged(self):
        """حذف مسودة قيد يُسجَّل لقطة كاملة في التدقيق قبل اختفاء الصف.

        القيد المرحّل لا يُحذف أصلًا (يُعكس)، والحذف هنا للمسودة وحدها.
        """
        entry = JournalEntry.objects.create(
            company=self.company,
            branch=self.branch,
            number="JV-AUD-1",
            entry_date=datetime.date.today(),
            status=JournalEntry.Status.DRAFT,
            description="مسودة للتدقيق",
        )
        resp = self.client.delete(f"/api/accounting/journals/{entry.pk}/")
        self.assertEqual(resp.status_code, 204, resp.content)
        log = AuditLog.objects.filter(resource_type="journal_entry", action="delete", object_id=str(entry.pk)).latest(
            "id"
        )
        self.assertEqual(log.user_id, self.user.pk)
        self.assertEqual(log.details["snapshot"]["number"], "JV-AUD-1")
        self.assertEqual(log.details["snapshot"]["status"], JournalEntry.Status.DRAFT)
