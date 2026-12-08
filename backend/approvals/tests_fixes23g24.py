"""fixes23 G24: بوابة الاعتماد المالي على كل أنواع المستندات.

طلب اعتماد مفتوح على مستند يمنع تنفيذه (ترحيل فاتورة بيع/شراء،
اعتماد أمر شراء، ترحيل دفعة مورّد، ترحيل حركة خزينة، اقتناء أصل)،
واعتماد يغطي المبلغ يسمح، واعتماد بمبلغ أقل أو طلب مرفوض يمنع.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account
from approvals.models import FinancialApprovalRequest
from approvals.tests import make_company
from assets.models import Asset, AssetCategory
from partners.services import create_customer_with_opening, create_supplier_with_opening
from purchasing.models import PurchaseInvoice, PurchaseOrder, SupplierPayment
from retail.models import SalesInvoice
from treasury.models import TreasuryAccount, TreasuryTransaction

DOC = FinancialApprovalRequest.DocType
STATUS = FinancialApprovalRequest.Status


class ApprovalGateTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user, self.approver, _ = make_company()
        self.today = datetime.date.today()
        self.customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=0)
        self.supplier = create_supplier_with_opening(company=self.company, name="مورّد", opening_balance=0)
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

    def _request(self, doc_type, document_id, amount, status=STATUS.PENDING):
        return FinancialApprovalRequest.objects.create(
            company=self.company,
            doc_type=doc_type,
            document_id=document_id,
            document_number=str(document_id),
            requested_amount=Decimal(amount),
            reason="اختبار",
            status=status,
            requested_by=self.user,
        )

    def _approve(self, req):
        req.status = STATUS.APPROVED
        req.save(update_fields=["status"])

    def test_sales_invoice_posting_blocked_until_approved(self):
        inv = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number="SI-1",
            invoice_date=self.today,
            total=Decimal("1000"),
        )
        req = self._request(DOC.SALES_INVOICE, inv.pk, "1000")
        inv.status = SalesInvoice.Status.POSTED
        with self.assertRaises(ValueError):
            inv.save(update_fields=["status"])
        self._approve(req)
        inv.save(update_fields=["status"])
        self.assertEqual(SalesInvoice.objects.get(pk=inv.pk).status, "POSTED")

    def test_purchase_invoice_posting_blocked_until_approved(self):
        inv = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number="PI-1",
            invoice_date=self.today,
            total=Decimal("2000"),
        )
        req = self._request(DOC.PURCHASE_INVOICE, inv.pk, "2000")
        inv.status = PurchaseInvoice.Status.POSTED
        with self.assertRaises(ValueError):
            inv.save(update_fields=["status"])
        self._approve(req)
        inv.save(update_fields=["status"])
        self.assertEqual(PurchaseInvoice.objects.get(pk=inv.pk).status, "POSTED")

    def test_purchase_order_approval_blocked_until_approved(self):
        order = PurchaseOrder.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number="PO-1",
            order_date=self.today,
            total=Decimal("3000"),
        )
        req = self._request(DOC.PURCHASE_ORDER, order.pk, "3000")
        order.status = PurchaseOrder.Status.APPROVED
        with self.assertRaises(ValueError):
            order.save(update_fields=["status"])
        self._approve(req)
        order.save(update_fields=["status"])
        self.assertEqual(PurchaseOrder.objects.get(pk=order.pk).status, "APPROVED")

    def test_supplier_payment_posting_blocked_until_approved(self):
        # البوابة داخل post_supplier_payment لا إشارة pre_save.
        from purchasing.services import create_supplier_payment, post_supplier_payment

        supplier = create_supplier_with_opening(
            company=self.company, name="مورّد دفعة", opening_balance=Decimal("10000")
        )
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
        self._approve(req)
        post_supplier_payment(payment, user=self.user)
        self.assertEqual(SupplierPayment.objects.get(pk=payment.pk).status, "POSTED")

    def test_treasury_movement_posting_blocked_until_approved(self):
        txn = TreasuryTransaction.objects.create(
            company=self.company,
            treasury_account=self.cash,
            kind=TreasuryTransaction.Kind.PAYMENT,
            amount=Decimal("5000"),
            transaction_date=self.today,
            counterpart_account=get_account(self.company, "6000"),
        )
        # البوابة داخل post_treasury_movement لا إشارة pre_save.
        from treasury.services import post_treasury_movement

        req = self._request(DOC.TREASURY_MOVEMENT, txn.pk, "5000")
        with self.assertRaises(ValueError):
            post_treasury_movement(txn, created_by=self.user)
        self.assertIsNone(TreasuryTransaction.objects.get(pk=txn.pk).journal_entry_id)
        self._approve(req)
        post_treasury_movement(txn, created_by=self.user)
        self.assertIsNotNone(TreasuryTransaction.objects.get(pk=txn.pk).journal_entry_id)

    def test_asset_purchase_blocked_until_approved(self):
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
        # البوابة داخل acquire_asset_cash لا إشارة pre_save.
        from assets.services import acquire_asset_cash

        req = self._request(DOC.ASSET_PURCHASE, asset.pk, "6000")
        with self.assertRaises(ValueError):
            acquire_asset_cash(asset, self.cash.pk, user=self.user)
        self._approve(req)
        acquire_asset_cash(asset, self.cash.pk, user=self.user)
        self.assertEqual(Asset.objects.get(pk=asset.pk).acquisition_source, "CASH")

    def test_rejected_or_insufficient_approval_blocks_and_no_request_passes(self):
        inv = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number="PI-2",
            invoice_date=self.today,
            total=Decimal("7000"),
        )
        # بلا طلب اعتماد: لا بوابة.
        inv.status = PurchaseInvoice.Status.POSTED
        inv.save(update_fields=["status"])
        inv.status = PurchaseInvoice.Status.DRAFT
        inv.save(update_fields=["status"])
        # طلب مرفوض: يمنع.
        req = self._request(DOC.PURCHASE_INVOICE, inv.pk, "7000", status=STATUS.REJECTED)
        inv.status = PurchaseInvoice.Status.POSTED
        with self.assertRaises(ValueError):
            inv.save(update_fields=["status"])
        # اعتماد بمبلغ أقل من مبلغ المستند: يمنع.
        req.status = STATUS.APPROVED
        req.requested_amount = Decimal("6000")
        req.save(update_fields=["status", "requested_amount"])
        with self.assertRaises(ValueError):
            inv.save(update_fields=["status"])
        # اعتماد يغطي المبلغ: يمر.
        req.requested_amount = Decimal("7000")
        req.save(update_fields=["requested_amount"])
        inv.save(update_fields=["status"])
        self.assertEqual(PurchaseInvoice.objects.get(pk=inv.pk).status, "POSTED")
