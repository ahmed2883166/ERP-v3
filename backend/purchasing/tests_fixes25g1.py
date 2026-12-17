"""fixes25 G1: مسودة دفعة مورّد تتيح طلب الاعتماد قبل الصرف.

المسودة بلا حركة خزينة ولا قيد ولا أثر على المستحق؛ ترحيلها
مرفوض ما دام طلب الاعتماد مفتوحًا، وبعد الاعتماد تُرحَّل مرة
واحدة. الإنشاء بلا draft يبقى مرحّلًا فورًا كما كان.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import JournalEntry
from accounting.services import get_account
from approvals.models import FinancialApprovalRequest
from approvals.services import create_approval_request
from partners.services import create_supplier_with_opening
from purchasing.models import SupplierPayment
from purchasing.services import create_supplier_payment, post_supplier_payment, supplier_outstanding
from purchasing.tests import make_company
from treasury.models import TreasuryAccount, TreasuryTransaction


class SupplierPaymentDraftTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد", opening_balance=Decimal("5000"))
        cls.cash = TreasuryAccount.objects.create(
            company=cls.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(cls.company, "1000"),
            current_balance=Decimal("10000"),
        )
        cls.today = datetime.date.today()

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.cash.refresh_from_db()
        self.supplier.refresh_from_db()

    def _draft(self, amount="2000"):
        return create_supplier_payment(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            treasury_account=self.cash,
            payment_date=self.today,
            amount=Decimal(amount),
            user=self.user,
            draft=True,
        )

    def test_draft_has_no_treasury_journal_or_outstanding_effect(self):
        journals_before = JournalEntry.objects.filter(company=self.company).count()
        payment = self._draft()
        self.assertEqual(payment.status, SupplierPayment.Status.DRAFT)
        self.assertIsNone(payment.treasury_transaction_id)
        self.assertEqual(TreasuryTransaction.objects.count(), 0)
        self.assertEqual(JournalEntry.objects.filter(company=self.company).count(), journals_before)
        self.assertEqual(supplier_outstanding(self.company, self.supplier), Decimal("5000.00"))
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("10000"))

    def test_post_blocked_until_approval_then_posts_once(self):
        payment = self._draft()
        req = create_approval_request(
            self.company,
            doc_type=FinancialApprovalRequest.DocType.SUPPLIER_PAYMENT,
            document_id=payment.pk,
            user=self.user,
            reason="اعتماد قبل الصرف",
        )
        with self.assertRaises(ValueError):
            post_supplier_payment(payment, user=self.user, confirm_negative_treasury=True)
        payment.refresh_from_db()
        self.assertEqual(payment.status, SupplierPayment.Status.DRAFT)
        self.assertEqual(TreasuryTransaction.objects.count(), 0)

        req.status = FinancialApprovalRequest.Status.APPROVED
        req.save(update_fields=["status"])
        posted = post_supplier_payment(payment, user=self.user, confirm_negative_treasury=True)
        self.assertEqual(posted.status, SupplierPayment.Status.POSTED)
        self.assertIsNotNone(posted.treasury_transaction_id)
        self.assertEqual(supplier_outstanding(self.company, self.supplier), Decimal("3000.00"))
        with self.assertRaises(ValueError):
            post_supplier_payment(posted, user=self.user, confirm_negative_treasury=True)
        self.assertEqual(TreasuryTransaction.objects.count(), 1)

    def test_api_draft_then_post_action(self):
        resp = self.client.post(
            "/api/purchasing/payments/",
            {
                "branch": self.branch.pk,
                "supplier": self.supplier.pk,
                "treasury_account": self.cash.pk,
                "payment_date": str(self.today),
                "amount": "1000",
                "draft": True,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["status"], "DRAFT")
        self.assertEqual(TreasuryTransaction.objects.count(), 0)
        resp = self.client.post(
            f"/api/purchasing/payments/{resp.data['id']}/post/",
            {"confirm_negative_treasury": True},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], "POSTED")
        self.assertEqual(TreasuryTransaction.objects.count(), 1)

    def test_default_create_still_posts_immediately(self):
        payment = create_supplier_payment(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            treasury_account=self.cash,
            payment_date=self.today,
            amount=Decimal("500"),
            user=self.user,
            confirm_negative_treasury=True,
        )
        self.assertEqual(payment.status, SupplierPayment.Status.POSTED)
        self.assertIsNotNone(payment.treasury_transaction_id)
        self.assertEqual(supplier_outstanding(self.company, self.supplier), Decimal("4500.00"))
