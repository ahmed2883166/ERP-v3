"""منع تغيير ربط الخزينة بحساب الدليل بعد الحركات (1025 ← 1026)."""

import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError as DjangoValidationError
from django.test import RequestFactory, TestCase
from django.utils import timezone

from accounting.models import ChartOfAccount
from accounting.services import get_account, post_journal
from reports.services import cash_flow
from retail.tests import make_company

from .models import TreasuryAccount
from .serializers import TreasuryAccountSerializer
from .services import post_treasury_transaction


class TreasuryAccountRelinkTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.old = ChartOfAccount.objects.create(
            company=self.company, code="1025", name_ar="نقدية مخصصة قديمة", kind="asset"
        )
        self.new = ChartOfAccount.objects.create(
            company=self.company, code="1026", name_ar="نقدية مخصصة جديدة", kind="asset"
        )
        self.treasury = TreasuryAccount.objects.create(
            company=self.company, name="خزينة مخصصة", account=self.old, branch=self.branch
        )

    def _serializer(self, account):
        data = {
            "name": self.treasury.name,
            "kind": "CASH",
            "account": account.pk,
            "branch": self.branch.pk,
        }
        request = RequestFactory().put("/api/treasury/accounts/", data)
        request.user = self.user
        return TreasuryAccountSerializer(instance=self.treasury, data=data, context={"request": request})

    def test_relink_before_movements_allowed(self):
        serializer = self._serializer(self.new)
        self.assertTrue(serializer.is_valid(), serializer.errors)
        serializer.save()
        self.treasury.refresh_from_db()
        self.assertEqual(self.treasury.account_id, self.new.pk)

    def test_relink_after_receipt_refused_and_cash_flow_keeps_old_account(self):
        today = timezone.localdate()
        post_treasury_transaction(
            company=self.company,
            treasury_account=self.treasury,
            kind="RECEIPT",
            amount=Decimal("100000"),
            transaction_date=today,
            counterpart_account=get_account(self.company, "4000"),
            created_by=self.user,
        )
        self.treasury.refresh_from_db()
        self.assertEqual(self.treasury.current_balance, Decimal("100000.00"))

        serializer = self._serializer(self.new)
        self.assertFalse(serializer.is_valid())
        self.assertIn("account", serializer.errors)

        # الحارس في النموذج نفسه يمنع التجاوز المباشر (إدارة/كود).
        self.treasury.account = self.new
        with self.assertRaises(DjangoValidationError):
            self.treasury.save()
        self.treasury.refresh_from_db()
        self.assertEqual(self.treasury.account_id, self.old.pk)

        # الربط لم يتغير، فالتدفقات التاريخية ما زالت ترى 1025 نقدية.
        result = cash_flow(self.company, today, today)
        self.assertEqual(result["net_cash_flow"], "100000.00")
        self.assertEqual(result["closing_cash"], "100000.00")
        self.assertEqual(result["check_difference"], "0.00")

    def test_relink_after_manual_journal_on_custom_account_refused(self):
        post_journal(
            company=self.company,
            entry_date=datetime.date.today(),
            description="قيد يدوي على النقدية المخصصة",
            lines=[
                {"account": self.old, "debit": Decimal("5000"), "credit": Decimal("0")},
                {"account": get_account(self.company, "4000"), "debit": Decimal("0"), "credit": Decimal("5000")},
            ],
            created_by=self.user,
            branch=self.branch,
        )
        serializer = self._serializer(self.new)
        self.assertFalse(serializer.is_valid())
        self.assertIn("account", serializer.errors)

    def test_same_account_update_still_allowed_after_movements(self):
        post_treasury_transaction(
            company=self.company,
            treasury_account=self.treasury,
            kind="RECEIPT",
            amount=Decimal("1000"),
            transaction_date=timezone.localdate(),
            counterpart_account=get_account(self.company, "4000"),
            created_by=self.user,
        )
        serializer = self._serializer(self.old)
        self.assertTrue(serializer.is_valid(), serializer.errors)
        serializer.save()
