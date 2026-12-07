"""fixes14: فرع تحصيل فاتورة الزيارة يجب أن يطابق فرع الفاتورة وشركتها،
وحساب الخزينة من الشركة نفسها (ومن الفرع نفسه إن كان مربوطًا بفرع)."""

from decimal import Decimal

from accounting.services import get_account, seed_default_chart
from core.models import Branch
from core.services import create_company_with_setup
from treasury.models import TreasuryAccount

from .models import VisitPayment
from .tests import MedicalBase


class CollectBranchValidationTests(MedicalBase):
    def setUp(self):
        super().setUp()
        _, self.posted, _ = self._full_visit()
        self.branch2 = Branch.objects.create(company=self.company, name="فرع ثانٍ")
        other = create_company_with_setup(name="شركة أخرى", currency_code="EGP", country="EG")
        seed_default_chart(other)
        self.other_company = other
        self.foreign_branch = other.branches.filter(is_main=True).first()
        self.foreign_cash = TreasuryAccount.objects.create(
            company=other,
            name="صندوق غريب",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(other, "1000"),
            branch=self.foreign_branch,
            current_balance=Decimal("1000"),
        )
        self.branch2_cash = TreasuryAccount.objects.create(
            company=self.company,
            name="صندوق الفرع الثاني",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            branch=self.branch2,
            current_balance=Decimal("1000"),
        )

    def _collect(self, branch, treasury):
        return self.client.post(
            f"/api/medical/visit-invoices/{self.posted['id']}/collect/",
            {
                "branch": branch.pk,
                "treasury_account": treasury.pk,
                "kind": "PATIENT",
                "payment_date": self.today,
                "amount": "100",
            },
            format="json",
        )

    def test_foreign_company_branch_refused(self):
        resp = self._collect(self.foreign_branch, self.cash)
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(VisitPayment.objects.count(), 0)

    def test_other_branch_same_company_refused(self):
        resp = self._collect(self.branch2, self.cash)
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(VisitPayment.objects.count(), 0)

    def test_foreign_treasury_refused(self):
        resp = self._collect(self.branch, self.foreign_cash)
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(VisitPayment.objects.count(), 0)
        self.foreign_cash.refresh_from_db()
        self.assertEqual(self.foreign_cash.current_balance, Decimal("1000"))

    def test_treasury_of_other_branch_refused(self):
        resp = self._collect(self.branch, self.branch2_cash)
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(VisitPayment.objects.count(), 0)

    def test_matching_branch_collect_still_works(self):
        resp = self._collect(self.branch, self.cash)
        self.assertEqual(resp.status_code, 201, resp.content)
        payment = VisitPayment.objects.get()
        self.assertEqual(payment.branch_id, self.branch.pk)
        self.assertEqual(payment.company_id, self.company.pk)
