"""مطابقة نهائية للمشتريات: أمر شراء → إذن استلام → فاتورة → دفعة
جزئية → مرتجع → دفعة أخيرة، مع إثبات بعد كل خطوة أن:
- مستحق المورّد الفرعي (supplier_outstanding) = دائن 2000 في الأستاذ.
- 2020 (مستلم غير مفوتر) يصفر بعد الفاتورة ويبقى صفرًا للنهاية.
- قيمة المخزون الفرعية (stock_value) = مدين 1200 في الأستاذ."""

import datetime
from decimal import Decimal

from django.db.models import Sum
from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import effective_journal_lines, get_account
from partners.services import create_supplier_with_opening
from purchasing.models import (
    GoodsReceiptNote,
    PurchaseInvoice,
    PurchaseOrder,
    PurchaseReturn,
    PurchaseReturnLine,
)
from purchasing.services import (
    create_supplier_payment,
    post_goods_receipt,
    post_purchase_invoice,
    post_purchase_return,
    supplier_outstanding,
)
from purchasing.tests import make_approver, make_company
from retail.costing import stock_value
from retail.models import Product, Stock
from treasury.models import TreasuryAccount


class PurchasingFinalReconciliationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.approver = make_approver(cls.company, cls.branch)
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد مطابقة", opening_balance=0)
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف مطابقة",
            sku="REC-Q1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
        )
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
        self.approver.refresh_from_db()
        self.cash.refresh_from_db()
        self.product.refresh_from_db()
        self.supplier.refresh_from_db()

    def _gl(self, code):
        """رصيد الحساب مدين−دائن من القيود الفعالة."""
        agg = (
            effective_journal_lines(self.company).filter(account__code=code).aggregate(d=Sum("debit"), c=Sum("credit"))
        )
        return (agg["d"] or Decimal("0")) - (agg["c"] or Decimal("0"))

    def _assert_reconciled(self, *, stock_qty, inventory, grni_credit, payable_credit):
        # المخزون الفرعي = 1200، والمستحق الفرعي = دائن 2000.
        qty = sum(
            (r.quantity for r in Stock.objects.filter(branch=self.branch, product=self.product)),
            Decimal("0"),
        )
        self.assertEqual(qty, Decimal(stock_qty))
        self.assertEqual(stock_value(self.company, self.branch, self.product), Decimal(inventory))
        self.assertEqual(self._gl("1200"), Decimal(inventory))
        self.assertEqual(self._gl("2020"), -Decimal(grni_credit))
        self.assertEqual(self._gl("2000"), -Decimal(payable_credit))
        self.assertEqual(supplier_outstanding(self.company, self.supplier), Decimal(payable_credit))

    def test_po_grn_invoice_payment_return_final_settlement(self):
        # 1) أمر شراء 20 × 50 = 1,000 واعتماده — لا أثر محاسبي بعد.
        resp = self.client.post(
            "/api/purchasing/orders/",
            {
                "branch": self.branch.pk,
                "supplier": self.supplier.pk,
                "order_date": str(self.today),
                "lines": [{"product": self.product.pk, "quantity": "20", "unit_cost": "50", "tax_rate": "0"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        order_id = resp.data["id"]
        self.client.force_authenticate(user=self.approver)
        resp = self.client.post(f"/api/purchasing/orders/{order_id}/approve/", {}, format="json")
        self.client.force_authenticate(user=self.user)
        self.assertEqual(resp.status_code, 200, resp.content)
        order = PurchaseOrder.objects.get(pk=order_id)
        self._assert_reconciled(stock_qty="0", inventory="0", grni_credit="0", payable_credit="0")

        # 2) إذن استلام كامل: مخزون 1,000 مقابل 2020 دائن 1,000.
        resp = self.client.post(
            "/api/purchasing/goods-receipts/",
            {
                "branch": self.branch.pk,
                "supplier": self.supplier.pk,
                "purchase_order": order.pk,
                "receipt_date": str(self.today),
                "received_by_name": "أمين المخزن",
                "lines": [{"purchase_order_line": order.lines.get().pk, "received_quantity": "20"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        grn = post_goods_receipt(GoodsReceiptNote.objects.get(pk=resp.data["id"]), user=self.user)
        self._assert_reconciled(stock_qty="20", inventory="1000", grni_credit="1000", payable_credit="0")

        # 3) فاتورة المورّد: 2020 يصفر و2000 دائن 1,000 = المستحق الفرعي.
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_order=order,
            goods_receipt=grn,
            number="PI-REC-Q1",
            invoice_date=self.today,
        )
        invoice_line = invoice.lines.create(
            product=self.product,
            purchase_order_line=order.lines.get(),
            goods_receipt_line=grn.lines.get(),
            quantity=Decimal("20"),
            unit_cost=Decimal("50"),
            tax_rate=Decimal("0"),
        )
        post_purchase_invoice(invoice, user=self.user)
        self._assert_reconciled(stock_qty="20", inventory="1000", grni_credit="0", payable_credit="1000")

        # 4) دفعة جزئية 600 مخصصة للفاتورة: المستحق 400 في الفرعي والأستاذ.
        create_supplier_payment(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            treasury_account=self.cash,
            payment_date=self.today,
            amount=Decimal("600"),
            user=self.user,
            allocations=[{"invoice": invoice.pk, "amount": Decimal("600")}],
            confirm_negative_treasury=True,
        )
        self._assert_reconciled(stock_qty="20", inventory="1000", grni_credit="0", payable_credit="400")

        # 5) مرتجع 4 × 50 = 200: مخزون 16 بقيمة 800، والمستحق 200.
        pr = PurchaseReturn.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_invoice=invoice,
            number="PR-REC-Q1",
            return_date=self.today,
        )
        PurchaseReturnLine.objects.create(
            purchase_return=pr,
            product=self.product,
            invoice_line=invoice_line,
            quantity=Decimal("4"),
            unit_cost=Decimal("50"),
            tax_rate=Decimal("0"),
        )
        post_purchase_return(pr, user=self.user)
        self._assert_reconciled(stock_qty="16", inventory="800", grni_credit="0", payable_credit="200")

        # 6) الدفعة الأخيرة 200: إقفال كامل — 2000 و2020 والمستحق صفر.
        create_supplier_payment(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            treasury_account=self.cash,
            payment_date=self.today,
            amount=Decimal("200"),
            user=self.user,
            allocations=[{"invoice": invoice.pk, "amount": Decimal("200")}],
            confirm_negative_treasury=True,
        )
        self._assert_reconciled(stock_qty="16", inventory="800", grni_credit="0", payable_credit="0")
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("9200"))
