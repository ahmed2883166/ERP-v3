"""إيصال/دفعة معكوس قيده لا يخصم من المستحق — الأرصدة الثلاثة متفقة.

المستحق على الشاشة (customer_outstanding / supplier_outstanding)
ورصيد الكشف (partner_statement) ورصيد الدليل (1100/2000) يجب أن
تتفق بعد عكس قيد تحصيل/دفعة: العكس يلغي الأثر المحاسبي فيعود
المستحق كما كان. يشمل: الأعمار، وحد الائتمان، وخريطة سداد الفواتير،
والمتبقي للتخصيص.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import effective_journal_lines, post_journal, reverse_journal
from partners.services import create_customer_with_opening, create_supplier_with_opening
from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine
from purchasing.services import (
    create_supplier_payment,
    post_purchase_invoice,
    purchase_invoice_payment_map,
    purchase_invoice_remaining_for_allocation,
    supplier_outstanding,
)
from purchasing.tests import make_company
from reports.services import ap_aging, ar_aging, partner_statement
from retail.models import Product, SalesInvoice, SalesInvoiceLine
from retail.services import (
    create_customer_receipt,
    customer_outstanding,
    invoice_remaining_for_allocation,
    post_sales_invoice,
    sales_invoice_payment_map,
)
from treasury.models import TreasuryAccount


def gl(company, code):
    lines = effective_journal_lines(company).filter(account__code=code)
    return sum((row.debit - row.credit for row in lines), Decimal("0"))


class ReversedSettlementTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.today = datetime.date.today()
        self.customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=0)
        self.supplier = create_supplier_with_opening(company=self.company, name="مورّد", opening_balance=0)
        from accounting.services import get_account

        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("100000"),
        )
        post_journal(
            company=self.company,
            entry_date=self.today,
            description="تمويل",
            lines=[
                {"account": get_account(self.company, "1000"), "debit": Decimal("100000"), "credit": Decimal("0")},
                {"account": get_account(self.company, "3000"), "debit": Decimal("0"), "credit": Decimal("100000")},
            ],
            created_by=self.user,
        )
        self.service = Product.objects.create(
            company=self.company,
            name="خدمة",
            sku="SVC-REV",
            purchase_price=Decimal("0"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
            is_service=True,
        )
        self.product = Product.objects.create(
            company=self.company,
            name="صنف",
            sku="P-REV",
            purchase_price=Decimal("100"),
            sale_price=Decimal("120"),
            cost_method="FIFO",
        )

    def _sales_invoice(self, customer, amount, number):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=customer,
            number=number,
            invoice_date=self.today,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.service,
            quantity=Decimal("1"),
            unit_price=Decimal(amount),
            tax_rate=Decimal("0"),
        )
        return post_sales_invoice(invoice, created_by=self.user)

    def _purchase_invoice(self, supplier, amount, number):
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=supplier,
            number=number,
            invoice_date=self.today,
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("1"),
            unit_cost=Decimal(amount),
            tax_rate=Decimal("0"),
        )
        return post_purchase_invoice(invoice, user=self.user)

    def _statement_balance(self, kind, partner):
        return Decimal(partner_statement(self.company, kind, partner, self.today, self.today)["closing_balance"])

    def test_reversed_supplier_payment_restores_outstanding(self):
        """مثال البلاغ: فاتورة شراء 10,000 + دفعة 4,000 + عكس قيد
        الدفعة → المستحق يعود 10,000 لا 6,000."""
        invoice = self._purchase_invoice(self.supplier, "10000", "P-REV-1")
        self.assertEqual(supplier_outstanding(self.company, self.supplier), Decimal("10000.00"))
        payment = create_supplier_payment(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            treasury_account=self.cash,
            payment_date=self.today,
            amount=Decimal("4000"),
            user=self.user,
        )
        self.assertEqual(supplier_outstanding(self.company, self.supplier), Decimal("6000.00"))
        reverse_journal(payment.treasury_transaction.journal_entry, created_by=self.user)
        # الأرصدة الثلاثة: المستحق = الكشف = الدليل.
        self.assertEqual(supplier_outstanding(self.company, self.supplier), Decimal("10000.00"))
        self.assertEqual(self._statement_balance("supplier", self.supplier), Decimal("10000.00"))
        self.assertEqual(gl(self.company, "2000"), Decimal("-10000"))
        self.assertEqual(Decimal(ap_aging(self.company, self.today)["total"]), Decimal("10000.00"))
        self.assertEqual(
            purchase_invoice_payment_map(self.company, [invoice])[invoice.pk]["remaining_amount"],
            Decimal("10000.00"),
        )
        # التحصيل الكامل أصبح مسموحًا مجددًا بعد العكس.
        create_supplier_payment(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            treasury_account=self.cash,
            payment_date=self.today,
            amount=Decimal("10000"),
            user=self.user,
        )
        self.assertEqual(supplier_outstanding(self.company, self.supplier), Decimal("0.00"))

    def test_reversed_customer_receipt_restores_outstanding(self):
        invoice = self._sales_invoice(self.customer, "10000", "S-REV-1")
        self.assertEqual(customer_outstanding(self.company, self.customer), Decimal("10000.00"))
        receipt = create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.cash,
            amount=Decimal("4000"),
            receipt_date=self.today,
            created_by=self.user,
        )
        self.assertEqual(customer_outstanding(self.company, self.customer), Decimal("6000.00"))
        reverse_journal(receipt.treasury_transaction.journal_entry, created_by=self.user)
        self.assertEqual(customer_outstanding(self.company, self.customer), Decimal("10000.00"))
        self.assertEqual(self._statement_balance("customer", self.customer), Decimal("10000.00"))
        self.assertEqual(gl(self.company, "1100"), Decimal("10000"))
        self.assertEqual(Decimal(ar_aging(self.company, self.today)["total"]), Decimal("10000.00"))
        self.assertEqual(
            sales_invoice_payment_map(self.company, [invoice])[invoice.pk]["remaining_amount"],
            Decimal("10000.00"),
        )
        create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.cash,
            amount=Decimal("10000"),
            receipt_date=self.today,
            created_by=self.user,
        )
        self.assertEqual(customer_outstanding(self.company, self.customer), Decimal("0.00"))

    def test_reversed_allocated_payment_restores_invoice_remaining(self):
        invoice = self._purchase_invoice(self.supplier, "10000", "P-REV-2")
        payment = create_supplier_payment(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            treasury_account=self.cash,
            payment_date=self.today,
            amount=Decimal("4000"),
            allocations=[{"invoice": invoice.pk, "amount": "4000"}],
            user=self.user,
        )
        self.assertEqual(purchase_invoice_remaining_for_allocation(self.company, invoice), Decimal("6000.00"))
        reverse_journal(payment.treasury_transaction.journal_entry, created_by=self.user)
        self.assertEqual(purchase_invoice_remaining_for_allocation(self.company, invoice), Decimal("10000.00"))
        self.assertEqual(supplier_outstanding(self.company, self.supplier), Decimal("10000.00"))
        # إعادة الدفع بالتخصيص نفسه مسموحة بعد العكس.
        create_supplier_payment(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            treasury_account=self.cash,
            payment_date=self.today,
            amount=Decimal("4000"),
            allocations=[{"invoice": invoice.pk, "amount": "4000"}],
            user=self.user,
        )
        self.assertEqual(supplier_outstanding(self.company, self.supplier), Decimal("6000.00"))

    def test_reversed_allocated_receipt_restores_invoice_remaining(self):
        invoice = self._sales_invoice(self.customer, "10000", "S-REV-2")
        receipt = create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.cash,
            amount=Decimal("4000"),
            receipt_date=self.today,
            allocations=[{"invoice": invoice.pk, "amount": "4000"}],
            created_by=self.user,
        )
        self.assertEqual(invoice_remaining_for_allocation(self.company, invoice), Decimal("6000.00"))
        reverse_journal(receipt.treasury_transaction.journal_entry, created_by=self.user)
        self.assertEqual(invoice_remaining_for_allocation(self.company, invoice), Decimal("10000.00"))
        self.assertEqual(customer_outstanding(self.company, self.customer), Decimal("10000.00"))

    def test_credit_limit_counts_reversed_receipt_as_unpaid(self):
        """حد الائتمان يُحسب من المستحق الفعّال: إيصال معكوس لا
        يفتح حدًا وهميًا لبيع جديد."""
        limited = create_customer_with_opening(company=self.company, name="عميل محدود", opening_balance=0)
        limited.credit_limit = Decimal("10000")
        limited.save(update_fields=["credit_limit"])
        self._sales_invoice(limited, "10000", "S-LIM-1")
        create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=limited,
            treasury_account=self.cash,
            amount=Decimal("4000"),
            receipt_date=self.today,
            created_by=self.user,
        )
        # قبل العكس: المستحق 6,000 فيسمح بفاتورة 4,000 (المجموع = الحد).
        self._sales_invoice(limited, "4000", "S-LIM-2")
        # عميل ثانٍ بالحالة نفسها لكن يُعكس إيصاله: الحد مغلق.
        limited2 = create_customer_with_opening(company=self.company, name="عميل محدود 2", opening_balance=0)
        limited2.credit_limit = Decimal("10000")
        limited2.save(update_fields=["credit_limit"])
        self._sales_invoice(limited2, "10000", "S-LIM-3")
        receipt2 = create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=limited2,
            treasury_account=self.cash,
            amount=Decimal("4000"),
            receipt_date=self.today,
            created_by=self.user,
        )
        reverse_journal(receipt2.treasury_transaction.journal_entry, created_by=self.user)
        self.assertEqual(customer_outstanding(self.company, limited2), Decimal("10000.00"))
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=limited2,
            number="S-LIM-4",
            invoice_date=self.today,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.service,
            quantity=Decimal("1"),
            unit_price=Decimal("4000"),
            tax_rate=Decimal("0"),
        )
        with self.assertRaisesMessage(ValueError, "تجاوز حد الائتمان"):
            post_sales_invoice(invoice, created_by=self.user)
