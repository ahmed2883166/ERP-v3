"""fixes12-F بند 10: فرع تحصيل مستخلص المقاولات."""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account
from contracting.models import BOQItem, BillingLine, Contract, ProgressBilling, Project
from contracting.services import approve_billing, collect_billing
from contracting.tests import make_company
from core.models import Branch, User
from core.services import create_company_with_setup
from partners.services import create_customer_with_opening
from treasury.models import TreasuryAccount


class CollectBillingBranchTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user, _ = make_company()
        self.approver = User.objects.create_user(
            username="approver", password="x", company=self.company, branch=self.branch
        )
        self.branch_b = Branch.objects.create(company=self.company, name="فرع ب", is_main=False)
        self.customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=0)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="صندوق أ",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("0"),
        )
        project = Project.objects.create(
            company=self.company, branch=self.branch, name="برج", client=self.customer, status="ACTIVE"
        )
        contract = Contract.objects.create(
            company=self.company,
            project=project,
            number="C-1",
            title="عقد",
            amount=Decimal("100000"),
            retention_rate=Decimal("10"),
            status="ACTIVE",
        )
        boq = BOQItem.objects.create(
            company=self.company,
            project=project,
            code="B1",
            description="خرسانة",
            unit="م3",
            quantity=Decimal("100"),
            unit_price=Decimal("1000"),
        )
        billing = ProgressBilling.objects.create(
            company=self.company,
            project=project,
            contract=contract,
            number="PB-1",
            billing_date=datetime.date.today(),
            retention_rate=Decimal("10"),
        )
        BillingLine.objects.create(
            billing=billing, boq_item=boq, executed_quantity=Decimal("40"), unit_price=Decimal("1000")
        )
        self.billing = approve_billing(
            billing.pk, actor=self.approver, company=self.company
        )  # إجمالي 40,000، صافي 36,000

    def _collect(self, branch, treasury=None):
        return collect_billing(
            company=self.company,
            branch=branch,
            billing=self.billing,
            treasury_account=treasury or self.cash,
            collection_date=datetime.date.today(),
            amount=Decimal("10000"),
            user=self.user,
        )

    def test_foreign_branch_and_mismatches_refused(self):
        other = create_company_with_setup(name="شركة أخرى")
        foreign_branch = other.branches.filter(is_main=True).first()
        with self.assertRaises(ValueError):
            self._collect(foreign_branch)
        with self.assertRaises(ValueError):
            self._collect(self.branch_b)  # فرع مختلف عن فرع المشروع
        cash_b = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch_b,
            name="صندوق ب",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("0"),
        )
        with self.assertRaises(ValueError):
            self._collect(self.branch, treasury=cash_b)  # خزينة فرع آخر
        collection = self._collect(self.branch)
        self.assertEqual(collection.branch_id, self.branch.pk)
        self.assertEqual(collection.amount, Decimal("10000"))
