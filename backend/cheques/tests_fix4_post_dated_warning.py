"""خدمي 11 (دفعة 4): شيك وارد مؤجل والعلم مطفأ — تحذير صريح لا صمت.

الافتراضي لا يتغير (لا قيد أوراق قبض قبل التفعيل)، لكن صف الشيك
يعلن ذلك: ``post_dated_posting_enabled=False`` وتحذير عربي يسمّي
بقاء الذمة على العميل 1100 وطريق التفعيل بلا أثر رجعي.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account
from core.services import create_fiscal_year
from modules.tests import make_company
from partners.services import create_customer_with_opening
from treasury.models import TreasuryAccount

from .models import Cheque
from .serializers import ChequeSerializer
from .services import create_cheque


class PostDatedWarningWhenFlagOffTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.user = make_company()
        cls.today = datetime.date.today()
        create_fiscal_year(cls.company, cls.today.year)
        create_fiscal_year(cls.company, cls.today.year + 1)
        # العلم مطفأ صراحة — هذا هو الافتراضي محل البند.
        cls.company.post_dated_cheques_enabled = False
        cls.company.save(update_fields=["post_dated_cheques_enabled"])
        cls.branch = cls.company.branches.filter(is_main=True).first()
        cls.bank = TreasuryAccount.objects.create(
            company=cls.company,
            branch=cls.branch,
            name="بنك تحذير الشيك",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(cls.company, "1010"),
            opening_balance=Decimal("50000"),
            current_balance=Decimal("50000"),
        )
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل تحذير الشيك", opening_balance=0)

    def _received(self, number="CH-FIX4"):
        return create_cheque(
            company=self.company,
            kind=Cheque.Kind.RECEIVED,
            allocate_to_balance=True,
            cheque_number=number,
            bank_name="بنك مصر",
            amount=Decimal("11400"),
            issue_date=self.today,
            due_date=self.today + datetime.timedelta(days=30),
            customer=self.customer,
            treasury_account=self.bank,
            branch=self.branch,
            created_by=self.user,
        )

    def test_received_post_dated_cheque_carries_explicit_warning(self):
        cheque = self._received()
        data = ChequeSerializer(cheque).data
        self.assertFalse(data["post_dated_posting_enabled"])
        self.assertIn("أوراق قبض", data["accounting_warning_ar"])
        self.assertIn("1100", data["accounting_warning_ar"])
        self.assertIn("بلا أثر رجعي", data["accounting_warning_ar"])

    def test_warning_visible_through_api_list(self):
        self._received("CH-FIX4-API")
        client = APIClient()
        client.force_authenticate(user=self.user)
        resp = client.get("/api/cheques/cheques/")
        self.assertEqual(resp.status_code, 200, resp.content)
        rows = resp.data["results"] if isinstance(resp.data, dict) else resp.data
        row = next(r for r in rows if r["cheque_number"] == "CH-FIX4-API")
        self.assertIn("أوراق قبض", row["accounting_warning_ar"])

    def test_no_warning_when_flag_enabled(self):
        cheque = self._received("CH-FIX4-ON")
        self.company.post_dated_cheques_enabled = True
        self.company.save(update_fields=["post_dated_cheques_enabled"])
        cheque.refresh_from_db()
        data = ChequeSerializer(cheque).data
        self.assertTrue(data["post_dated_posting_enabled"])
        self.assertEqual(data["accounting_warning_ar"], "")
