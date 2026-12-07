"""fixes20 B: فائض سداد بعد مرتجع، شرائح أعمار من الاستحقاق، مخزن GRN."""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account
from partners.models import Customer, Supplier
from purchasing.models import (
    GoodsReceiptLine,
    GoodsReceiptNote,
    PaymentAllocation,
    PurchaseInvoice,
    PurchaseInvoiceLine,
    PurchaseOrder,
    PurchaseReturn,
    SupplierPayment,
)
from purchasing.services import _grn_warehouse, purchase_invoice_payment_map
from reports.services import ap_aging, ar_aging
from reports.tests_ap_aging import make_company
from retail.models import CustomerReceipt, Product, ReceiptAllocation, SalesInvoice, SalesReturn
from retail.services import sales_invoice_payment_map
from treasury.models import TreasuryAccount
from warehouses.models import Warehouse


class Fixes20bTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.today = datetime.date.today()
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
        )
        self.product = Product.objects.create(
            company=self.company,
            name="صنف",
            sku="F20B",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )

    def _sales_invoice(self, customer, number, total, invoice_days_ago=0, due_days_ago=None):
        return SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=customer,
            number=number,
            invoice_date=self.today - datetime.timedelta(days=invoice_days_ago),
            due_date=(self.today - datetime.timedelta(days=due_days_ago)) if due_days_ago is not None else None,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.POSTED,
            total=Decimal(str(total)),
        )

    def _purchase_invoice(self, supplier, number, total, invoice_days_ago=0, due_days_ago=None):
        return PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=supplier,
            number=number,
            invoice_date=self.today - datetime.timedelta(days=invoice_days_ago),
            due_date=(self.today - datetime.timedelta(days=due_days_ago)) if due_days_ago is not None else None,
            status=PurchaseInvoice.Status.POSTED,
            total=Decimal(str(total)),
        )

    def test_sales_excess_after_return_and_aging_net(self):
        customer = Customer.objects.create(company=self.company, name="عميل")
        inv1 = self._sales_invoice(customer, "SI-1", 1000, invoice_days_ago=20)
        inv2 = self._sales_invoice(customer, "SI-2", 500, invoice_days_ago=10)
        receipt = CustomerReceipt.objects.create(
            company=self.company,
            branch=self.branch,
            customer=customer,
            treasury_account=self.cash,
            number="CR-1",
            receipt_date=self.today,
            amount=Decimal("1000"),
        )
        ReceiptAllocation.objects.create(receipt=receipt, invoice=inv1, amount=Decimal("1000"))
        # مرتجع آجل 300 بعد سداد الفاتورة كاملة: المستحق 700 والمدفوع 1000.
        SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=customer,
            sales_invoice=inv1,
            number="SR-1",
            return_date=self.today,
            status=SalesReturn.Status.POSTED,
            total=Decimal("300"),
        )
        status = sales_invoice_payment_map(self.company, [inv1, inv2])[inv1.pk]
        self.assertEqual(status["paid_amount"], Decimal("700.00"))  # مسقَّف بالمستحق
        self.assertEqual(status["remaining_amount"], Decimal("0.00"))
        self.assertEqual(status["excess_amount"], Decimal("300.00"))
        aging = ar_aging(self.company, self.today)
        # المتبقي الظاهر 500 (الفاتورة الثانية)، مقدم 300، الصافي 200.
        self.assertEqual(Decimal(aging["total"]), Decimal("500.00"))
        self.assertEqual(Decimal(aging["advances"]), Decimal("300.00"))
        self.assertEqual(Decimal(aging["net_total"]), Decimal("200.00"))
        row = aging["customers"][0]
        self.assertEqual(Decimal(row["advances"]), Decimal("300.00"))
        self.assertEqual(Decimal(row["net_total"]), Decimal("200.00"))

    def test_purchase_excess_after_return_and_aging_net(self):
        supplier = Supplier.objects.create(company=self.company, name="مورّد")
        inv1 = self._purchase_invoice(supplier, "PI-1", 1000, invoice_days_ago=20)
        inv2 = self._purchase_invoice(supplier, "PI-2", 500, invoice_days_ago=10)
        payment = SupplierPayment.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=supplier,
            treasury_account=self.cash,
            number="SP-1",
            payment_date=self.today,
            amount=Decimal("1000"),
        )
        PaymentAllocation.objects.create(payment=payment, invoice=inv1, amount=Decimal("1000"))
        PurchaseReturn.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=supplier,
            purchase_invoice=inv1,
            number="PR-1",
            return_date=self.today,
            status=PurchaseReturn.Status.POSTED,
            total=Decimal("300"),
        )
        status = purchase_invoice_payment_map(self.company, [inv1, inv2])[inv1.pk]
        self.assertEqual(status["paid_amount"], Decimal("700.00"))
        self.assertEqual(status["remaining_amount"], Decimal("0.00"))
        self.assertEqual(status["excess_amount"], Decimal("300.00"))
        aging = ap_aging(self.company, self.today)
        self.assertEqual(Decimal(aging["total"]), Decimal("500.00"))
        self.assertEqual(Decimal(aging["advances"]), Decimal("300.00"))
        self.assertEqual(Decimal(aging["net_total"]), Decimal("200.00"))

    def test_aging_buckets_age_from_due_date(self):
        customer = Customer.objects.create(company=self.company, name="عميل")
        # فاتورة قبل 100 يوم تستحق قبل 10 أيام: 1–30 لا 90+.
        self._sales_invoice(customer, "SI-DUE", 400, invoice_days_ago=100, due_days_ago=10)
        # بلا استحقاق قبل 45 يومًا: 31–60 بتاريخ الفاتورة.
        self._sales_invoice(customer, "SI-NODUE", 600, invoice_days_ago=45)
        aging = ar_aging(self.company, self.today)
        self.assertEqual(Decimal(aging["buckets"]["1_30"]), Decimal("400.00"))
        self.assertEqual(Decimal(aging["buckets"]["current"]), Decimal("0.00"))
        self.assertEqual(Decimal(aging["buckets"]["31_60"]), Decimal("600.00"))
        self.assertEqual(Decimal(aging["buckets"]["over_90"]), Decimal("0.00"))

        supplier = Supplier.objects.create(company=self.company, name="مورّد")
        self._purchase_invoice(supplier, "PI-DUE", 400, invoice_days_ago=100, due_days_ago=10)
        self._purchase_invoice(supplier, "PI-NODUE", 600, invoice_days_ago=45)
        aging = ap_aging(self.company, self.today)
        self.assertEqual(Decimal(aging["buckets"]["1_30"]), Decimal("400.00"))
        self.assertEqual(Decimal(aging["buckets"]["current"]), Decimal("0.00"))
        self.assertEqual(Decimal(aging["buckets"]["31_60"]), Decimal("600.00"))
        self.assertEqual(Decimal(aging["buckets"]["over_90"]), Decimal("0.00"))

    def test_grn_warehouse_fallback_to_branch_default(self):
        default_wh = Warehouse.objects.create(
            company=self.company, branch=self.branch, code="MAIN", name="الرئيسي", is_default=True
        )
        other_wh = Warehouse.objects.create(
            company=self.company, branch=self.branch, code="SUB", name="الفرعي", is_default=False
        )
        supplier = Supplier.objects.create(company=self.company, name="مورّد")
        invoice = self._purchase_invoice(supplier, "PI-WH", 500)
        # بند بلا إذن استلام: المخزن الافتراضي للفرع.
        line = PurchaseInvoiceLine.objects.create(
            invoice=invoice, product=self.product, quantity=Decimal("10"), unit_cost=Decimal("50")
        )
        self.assertEqual(_grn_warehouse(line, self.company, self.branch), default_wh)

        order = PurchaseOrder.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=supplier,
            number="PO-WH",
            order_date=self.today,
            status=PurchaseOrder.Status.APPROVED,
        )
        order_line = order.lines.create(product=self.product, quantity=Decimal("10"), unit_cost=Decimal("50"))
        # إذن بلا مخزن: الافتراضي أيضًا.
        grn = GoodsReceiptNote.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=supplier,
            purchase_order=order,
            number="GRN-1",
            receipt_date=self.today,
            warehouse=None,
        )
        grl = GoodsReceiptLine.objects.create(
            goods_receipt=grn,
            purchase_order_line=order_line,
            product=self.product,
            received_quantity=Decimal("10"),
            unit_cost=Decimal("50"),
        )
        line.goods_receipt_line = grl
        self.assertEqual(_grn_warehouse(line, self.company, self.branch), default_wh)
        # إذن بمخزن محدد: مخزنه هو، لا الافتراضي.
        grn.warehouse = other_wh
        grn.save(update_fields=["warehouse"])
        grl.goods_receipt = grn
        self.assertEqual(_grn_warehouse(line, self.company, self.branch), other_wh)
