"""دورة مشتريات كاملة كما يعملها محاسب: طلب شراء → أمر شراء → استلام →
فاتورة → مطابقة ثلاثية → سداد → مرتجع.

الشرط في كل خطوة: رصيد 2000 في الدفتر = المستحق الفرعي للمورّد = إجمالي
تقرير أعمار الموردين. أي فرق بين الثلاثة يعني ذمة تختلف باختلاف الشاشة
التي تنظر إليها — وهو أول ما يمسكه المحاسب.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import effective_journal_lines
from partners.services import create_supplier_with_opening
from purchasing.models import GoodsReceiptNote, PurchaseInvoice, PurchaseOrder, PurchaseReturn, PurchaseReturnLine
from purchasing.services import (
    create_supplier_payment,
    post_goods_receipt,
    post_purchase_invoice,
    post_purchase_return,
    supplier_outstanding,
)
from purchasing.tests import make_approver, make_company
from reports.services import ap_aging
from retail.models import Product, Stock
from treasury.models import TreasuryAccount
from accounting.services import get_account


class FullPurchaseCycleTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.approver = make_approver(cls.company, cls.branch)
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد الدورة", opening_balance=0)
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف الدورة",
            sku="PC-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="AVG",
            tax_rate=Decimal("0"),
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
        lines = effective_journal_lines(self.company).filter(account__code=code)
        return sum((line.credit - line.debit for line in lines), Decimal("0")).quantize(Decimal("0.01"))

    def _aging_total(self):
        aging = ap_aging(self.company, self.today, branch=self.branch)
        rows = aging.get("suppliers") or aging.get("rows") or []
        # net_total = أرصدة الفواتير + الأرصدة المدينة/المقدمة للمورّد: هو
        # الصافي الذي يطابق 2000، أما total فأرصدة دائنة فقط.
        return sum((Decimal(str(row.get("net_total", row.get("total")) or 0)) for row in rows), Decimal("0")).quantize(
            Decimal("0.01")
        )

    def _assert_three_way(self, expected, label):
        expected = Decimal(expected).quantize(Decimal("0.01"))
        self.assertEqual(self._gl("2000"), expected, f"رصيد 2000 بعد {label}")
        self.assertEqual(
            supplier_outstanding(self.company, self.supplier).quantize(Decimal("0.01")),
            expected,
            f"المستحق الفرعي بعد {label}",
        )
        self.assertEqual(self._aging_total(), expected, f"أعمار الموردين بعد {label}")

    def _order(self, qty="10", unit_cost="50"):
        resp = self.client.post(
            "/api/purchasing/orders/",
            {
                "branch": self.branch.pk,
                "supplier": self.supplier.pk,
                "order_date": str(self.today),
                "lines": [{"product": self.product.pk, "quantity": qty, "unit_cost": unit_cost, "tax_rate": "0"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        order_id = resp.data["id"]
        self.client.force_authenticate(user=self.approver)
        resp = self.client.post(f"/api/purchasing/orders/{order_id}/approve/", {}, format="json")
        self.client.force_authenticate(user=self.user)
        self.assertEqual(resp.status_code, 200, resp.content)
        return PurchaseOrder.objects.get(pk=order_id)

    def _grn(self, order, qty):
        resp = self.client.post(
            "/api/purchasing/goods-receipts/",
            {
                "branch": self.branch.pk,
                "supplier": self.supplier.pk,
                "purchase_order": order.pk,
                "receipt_date": str(self.today),
                "received_by_name": "أمين المخزن",
                "lines": [{"purchase_order_line": order.lines.get().pk, "received_quantity": qty}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return GoodsReceiptNote.objects.get(pk=resp.data["id"])

    def _invoice(self, order, grn, qty, unit_cost="50"):
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_order=order,
            goods_receipt=grn,
            invoice_date=self.today,
        )
        invoice.lines.create(
            product=self.product,
            purchase_order_line=order.lines.get(),
            goods_receipt_line=grn.lines.get(),
            quantity=Decimal(qty),
            unit_cost=Decimal(unit_cost),
            tax_rate=Decimal("0"),
        )
        return invoice

    def test_full_purchase_cycle_keeps_three_views_equal(self):
        # 1) أمر شراء معتمد
        order = self._order()
        self.assertEqual(order.status, PurchaseOrder.Status.APPROVED)
        self._assert_three_way("0", "اعتماد الأمر")

        # 2) استلام: 2020 ينفتح، ولا ذمة مورد بعد
        grn = self._grn(order, "10")
        post_goods_receipt(grn, user=self.user)
        self.assertEqual(Stock.objects.filter(branch=self.branch, product=self.product).count(), 1)
        self.assertEqual(self._gl("2020"), Decimal("500.00"))
        self._assert_three_way("0", "إذن الاستلام")

        # 3) فاتورة على الإذن: 2020 يُقفل، والذمة تُفتح
        invoice = self._invoice(order, grn, "10")
        post_purchase_invoice(invoice, user=self.user)
        invoice.refresh_from_db()
        self.assertEqual(self._gl("2020"), Decimal("0.00"))
        self._assert_three_way("500", "ترحيل الفاتورة")

        # 4) مطابقة ثلاثية: الأمر = الاستلام = الفاتورة
        order.refresh_from_db()
        self.assertEqual(order.total, invoice.total)
        self.assertEqual(order.lines.get().received_quantity, Decimal("10"))
        self.assertEqual(invoice.lines.get().quantity, Decimal("10"))

        # 5) سداد كامل: الذمة تُقفل في الثلاثة معًا
        create_supplier_payment(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            treasury_account=self.cash,
            payment_date=self.today,
            amount=Decimal("500"),
            user=self.user,
            allocations=[{"invoice": invoice.pk, "amount": "500"}],
            confirm_negative_treasury=True,
        )
        self._assert_three_way("0", "السداد الكامل")

        # 6) مرتجع: يفتح رصيدًا مدينًا على المورّد في الثلاثة معًا
        pr = PurchaseReturn.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_invoice=invoice,
            return_date=self.today,
        )
        PurchaseReturnLine.objects.create(
            purchase_return=pr,
            product=self.product,
            invoice_line=invoice.lines.get(),
            quantity=Decimal("2"),
            unit_cost=Decimal("50"),
            tax_rate=Decimal("0"),
        )
        post_purchase_return(pr, user=self.user)
        self._assert_three_way("-100", "المرتجع")

    def test_price_mismatch_invoice_is_variance_not_payable_confusion(self):
        """فاتورة بسعر أعلى من الاستلام: 5100 يحمل الفرق، والذمة تتبع الفاتورة
        في الثلاثة معًا (500 استلام + 50 فرق = 550)."""
        order = self._order()
        grn = self._grn(order, "10")
        post_goods_receipt(grn, user=self.user)
        invoice = self._invoice(order, grn, "10", unit_cost="55")
        post_purchase_invoice(invoice, user=self.user)
        # 5100 مدين 50 (فرق سعر الشراء فوق تكلفة الاستلام) — سالب في صيغة دائن−مدين.
        self.assertEqual(self._gl("5100"), Decimal("-50.00"))
        self._assert_three_way("550", "فاتورة بسعر أعلى")
