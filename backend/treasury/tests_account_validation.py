"""تحقق ترابط حساب الخزينة: شركة حساب الدليل والفرع ونوع الحساب."""

from django.test import RequestFactory, TestCase

from accounting.models import ChartOfAccount
from accounting.services import get_account
from core.models import Branch, Company
from retail.tests import make_company

from .models import TreasuryAccount
from .serializers import TreasuryAccountSerializer
from .services import TreasuryLinkError, validate_treasury_account_links


class TreasuryAccountValidationTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.cash_account = get_account(self.company, "1000")
        self.bank_account = get_account(self.company, "1010")
        self.foreign = Company.objects.create(name="شركة أخرى", currency=self.company.currency)
        self.foreign_branch = Branch.objects.create(company=self.foreign, name="فرع أجنبي")
        self.foreign_account = ChartOfAccount.objects.create(
            company=self.foreign, code="1000", name_ar="نقدية أجنبية", kind="asset"
        )

    def _serializer(self, data, instance=None):
        request = RequestFactory().post("/api/treasury/accounts/", data)
        request.user = self.user
        return TreasuryAccountSerializer(instance=instance, data=data, context={"request": request})

    def test_foreign_branch_refused(self):
        with self.assertRaises(TreasuryLinkError):
            validate_treasury_account_links(
                company=self.company, kind="CASH", account=self.cash_account, branch=self.foreign_branch
            )
        serializer = self._serializer(
            {"name": "صندوق", "kind": "CASH", "account": self.cash_account.pk, "branch": self.foreign_branch.pk}
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn("branch", serializer.errors)

    def test_foreign_account_refused(self):
        with self.assertRaises(TreasuryLinkError):
            validate_treasury_account_links(
                company=self.company, kind="CASH", account=self.foreign_account, branch=self.branch
            )
        serializer = self._serializer(
            {"name": "صندوق", "kind": "CASH", "account": self.foreign_account.pk, "branch": self.branch.pk}
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn("account", serializer.errors)

    def test_wrong_kind_account_refused(self):
        revenue = get_account(self.company, "4000")
        with self.assertRaises(TreasuryLinkError):
            validate_treasury_account_links(company=self.company, kind="CASH", account=revenue, branch=self.branch)
        serializer = self._serializer(
            {"name": "صندوق", "kind": "CASH", "account": revenue.pk, "branch": self.branch.pk}
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn("account", serializer.errors)

    def test_cash_bank_nature_mismatch_refused(self):
        with self.assertRaises(TreasuryLinkError):
            validate_treasury_account_links(
                company=self.company, kind="CASH", account=self.bank_account, branch=self.branch
            )
        with self.assertRaises(TreasuryLinkError):
            validate_treasury_account_links(
                company=self.company, kind="BANK", account=self.cash_account, branch=self.branch
            )

    def test_valid_create_and_update_refused_to_foreign(self):
        serializer = self._serializer(
            {"name": "صندوق", "kind": "CASH", "account": self.cash_account.pk, "branch": self.branch.pk}
        )
        self.assertTrue(serializer.is_valid(), serializer.errors)
        treasury = serializer.save(company=self.company)
        self.assertEqual(TreasuryAccount.objects.count(), 1)

        update = self._serializer(
            {
                "name": "صندوق",
                "kind": "CASH",
                "account": self.cash_account.pk,
                "branch": self.foreign_branch.pk,
            },
            instance=treasury,
        )
        self.assertFalse(update.is_valid())
        self.assertIn("branch", update.errors)
        treasury.refresh_from_db()
        self.assertEqual(treasury.branch_id, self.branch.pk)
