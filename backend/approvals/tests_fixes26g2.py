"""fixes26 G2: بوابة الاعتماد داخل دوال ترحيل الخزينة والأصل ودفعة
المورّد (assert_approval_gate) — لا اعتماد على إشارة pre_save.

حفظ مباشر بالحالة النهائية لم يعد يُفحص بالإشارة؛ الفحص عند
الترحيل الفعلي بالخدمة، وطلب مفتوح يمنع بلا قيد ولا حركة رصيد.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account
from approvals.models import FinancialApprovalRequest
from approvals.tests import make_company
from assets.models import Asset, AssetCategory
from assets.services import acquire_asset_cash
from partners.services import create_supplier_with_opening
from purchasing.services import create_supplier_payment, post_supplier_payment
from treasury.models import TreasuryAccount, TreasuryTransaction
from treasury.services import post_treasury_movement, post_treasury_transaction

DOC = FinancialApprovalRequest.DocType
STATUS = FinancialApprovalRequest.Status


class ApprovalGateInPostingFunctionsTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user, self.approver, _ = make_company()
        self.today = datetime.date.today()
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("100000"),
            opening_balance=Decimal("100000"),
        )
        from treasury.services import post_treasury_opening

        post_treasury_opening(self.cash)

    def _request(self, doc_type, document_id, amount):
        return FinancialApprovalRequest.objects.create(
            company=self.company,
            doc_type=doc_type,
            document_id=document_id,
            document_number=str(document_id),
            requested_amount=Decimal(amount),
            reason="اختبار",
            status=STATUS.PENDING,
            requested_by=self.user,
        )

    def _approve(self, req):
        req.status = STATUS.APPROVED
        req.save(update_fields=["status"])

    def test_treasury_movement_gate_inside_posting_function(self):
        txn = TreasuryTransaction.objects.create(
            company=self.company,
            treasury_account=self.cash,
            kind=TreasuryTransaction.Kind.PAYMENT,
            amount=Decimal("5000"),
            transaction_date=self.today,
            counterpart_account=get_account(self.company, "6000"),
        )
        req = self._request(DOC.TREASURY_MOVEMENT, txn.pk, "5000")
        with self.assertRaises(ValueError):
            post_treasury_movement(txn, created_by=self.user)
        txn.refresh_from_db()
        self.cash.refresh_from_db()
        self.assertIsNone(txn.journal_entry_id)
        self.assertEqual(self.cash.current_balance, Decimal("100000"))
        self._approve(req)
        post_treasury_movement(txn, created_by=self.user)
        txn.refresh_from_db()
        self.cash.refresh_from_db()
        self.assertIsNotNone(txn.journal_entry_id)
        self.assertEqual(self.cash.current_balance, Decimal("95000"))
        # ترحيل ثانٍ مرفوض.
        with self.assertRaises(ValueError):
            post_treasury_movement(txn, created_by=self.user)

    def test_treasury_transaction_creation_still_posts(self):
        txn = post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=Decimal("1000"),
            transaction_date=self.today,
            created_by=self.user,
        )
        self.assertIsNotNone(txn.journal_entry_id)
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("101000"))

    def test_supplier_payment_and_asset_gates_inside_posting_functions(self):
        supplier = create_supplier_with_opening(company=self.company, name="مورّد", opening_balance=Decimal("10000"))
        payment = create_supplier_payment(
            company=self.company,
            branch=self.branch,
            supplier=supplier,
            treasury_account=self.cash,
            payment_date=self.today,
            amount=Decimal("4000"),
            user=self.user,
            draft=True,
        )
        req = self._request(DOC.SUPPLIER_PAYMENT, payment.pk, "4000")
        with self.assertRaises(ValueError):
            post_supplier_payment(payment, user=self.user)
        self.assertEqual(TreasuryTransaction.objects.count(), 0)
        self._approve(req)
        post_supplier_payment(payment, user=self.user)
        payment.refresh_from_db()
        self.assertEqual(payment.status, "POSTED")

        category = AssetCategory.objects.create(company=self.company, code="CAT-1", name_ar="فئة")
        account = get_account(self.company, "1400")
        asset = Asset.objects.create(
            company=self.company,
            branch=self.branch,
            category=category,
            code="AST-1",
            name_ar="أصل",
            acquisition_date=self.today,
            depreciation_start_date=self.today,
            original_cost=Decimal("6000"),
            useful_life_months=60,
            asset_account=account,
            accumulated_depreciation_account=account,
            depreciation_expense_account=account,
            disposal_gain_account=account,
            disposal_loss_account=account,
        )
        req = self._request(DOC.ASSET_PURCHASE, asset.pk, "6000")
        with self.assertRaises(ValueError):
            acquire_asset_cash(asset, self.cash.pk, user=self.user)
        asset.refresh_from_db()
        self.assertFalse(asset.is_acquired)
        self._approve(req)
        acquire_asset_cash(asset, self.cash.pk, user=self.user)
        asset.refresh_from_db()
        self.assertTrue(asset.is_acquired)

    def test_no_signal_gate_on_direct_save(self):
        # لا إشارة للأنواع الثلاثة: الحفظ المباشر لا يُفحص، والبوابة
        # عند الترحيل بالخدمة فقط (المسار الرسمي).
        from approvals import signals

        self.assertFalse(hasattr(signals, "gate_supplier_payment_posting"))
        self.assertFalse(hasattr(signals, "gate_treasury_movement_posting"))
        self.assertFalse(hasattr(signals, "gate_asset_purchase"))
