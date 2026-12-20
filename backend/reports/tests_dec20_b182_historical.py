"""بند ١٨٢: عكس لاحق لا يعيد كتابة الماضي في الأعمار.

استرداد نقدي / تخصيص دفعة مقدمة / استهلاك مقدمات موردين / تكاليف إضافية
عُكست لاحقًا كانت تُستبعد من **كل** التواريخ، فتُعاد كتابة تقرير تاريخ
يسبق العكس. القاعدة: فعّالة حتى تاريخ العكس ثم تسقط.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account, post_journal, reverse_journal
from partners.services import create_customer_with_opening, create_supplier_with_opening
from procurement.models import CustomerRefund, LandedCostDocument
from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine, SupplierAdvance, SupplierAdvanceConsumption
from reports.services import ap_aging, ar_aging
from retail.costing import receive_stock
from retail.models import CustomerAdvance, CustomerAdvanceAllocation, Product, SalesInvoice, SalesInvoiceLine
from retail.services import create_customer_receipt, post_sales_invoice
from retail.tests import make_company
from treasury.models import TreasuryAccount, TreasuryTransaction
from treasury.services import post_treasury_transaction


class HistoricalReversalAgingTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.today = datetime.date.today()
        self.yesterday = self.today - datetime.timedelta(days=1)
        self.customer = create_customer_with_opening(company=self.company, name="عميل ١٨٢", opening_balance=0)
        self.supplier = create_supplier_with_opening(company=self.company, name="مورّد ١٨٢", opening_balance=0)
        self.product = Product.objects.create(
            company=self.company,
            name="صنف ١٨٢",
            sku="P-B182",
            purchase_price=Decimal("100"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("5000"),
            unit_cost=Decimal("100"),
            source_type="test",
            source_id="b182",
        )
        self.bank = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="بنك ١٨٢",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            opening_balance=Decimal("500000"),
            current_balance=Decimal("500000"),
        )

    def _sales_invoice(self, amount, number):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number=number,
            invoice_date=self.today - datetime.timedelta(days=30),
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal(amount) / Decimal("100"),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        post_sales_invoice(invoice, created_by=self.user)
        invoice.refresh_from_db()
        return invoice

    def _purchase_invoice(self, amount, number):
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number=number,
            invoice_date=self.today - datetime.timedelta(days=30),
            status=PurchaseInvoice.Status.DRAFT,
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal(amount) / Decimal("100"),
            unit_cost=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        from purchasing.services import post_purchase_invoice

        post_purchase_invoice(invoice, user=self.user)
        invoice.refresh_from_db()
        return invoice

    def test_customer_refund_reversed_later_keeps_the_past(self):
        self._sales_invoice("100000", "SI-B182-1")
        receipt = create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.bank,
            amount=Decimal("100000"),
            receipt_date=self.today - datetime.timedelta(days=20),
            created_by=self.user,
        )
        refund_txn = post_treasury_transaction(
            company=self.company,
            treasury_account=self.bank,
            kind=TreasuryTransaction.Kind.PAYMENT,
            amount=Decimal("40000"),
            transaction_date=self.yesterday,
            description="استرداد نقدي",
            counterpart_account=get_account(self.company, "1100"),
            created_by=self.user,
        )
        CustomerRefund.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            receipt=receipt,
            treasury_account=self.bank,
            treasury_transaction=refund_txn,
            refund_date=self.yesterday,
            amount=Decimal("40000"),
            status=CustomerRefund.Status.POSTED,
        )
        self.assertEqual(Decimal(ar_aging(self.company, self.yesterday)["total"]), Decimal("40000.00"))
        reverse_journal(refund_txn.journal_entry, created_by=self.user)
        self.assertEqual(Decimal(ar_aging(self.company, self.yesterday)["total"]), Decimal("40000.00"))
        self.assertEqual(Decimal(ar_aging(self.company, self.today)["total"]), Decimal("0.00"))

    def test_customer_advance_allocation_reversed_later_keeps_the_past(self):
        invoice = self._sales_invoice("100000", "SI-B182-2")
        advance = CustomerAdvance.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.bank,
            advance_date=self.today - datetime.timedelta(days=25),
            amount=Decimal("60000"),
            status=CustomerAdvance.Status.PARTIALLY_ALLOCATED,
        )
        entry = post_journal(
            company=self.company,
            entry_date=self.yesterday,
            description="تخصيص دفعة مقدمة",
            lines=[
                {"account": get_account(self.company, "2140"), "debit": Decimal("60000"), "credit": Decimal("0")},
                {"account": get_account(self.company, "1100"), "debit": Decimal("0"), "credit": Decimal("60000")},
            ],
            created_by=self.user,
        )
        CustomerAdvanceAllocation.objects.create(
            advance=advance,
            invoice=invoice,
            amount=Decimal("60000"),
            allocation_date=self.yesterday,
            journal_entry=entry,
        )
        self.assertEqual(Decimal(ar_aging(self.company, self.yesterday)["total"]), Decimal("40000.00"))
        reverse_journal(entry, created_by=self.user)
        self.assertEqual(Decimal(ar_aging(self.company, self.yesterday)["total"]), Decimal("40000.00"))
        self.assertEqual(Decimal(ar_aging(self.company, self.today)["total"]), Decimal("100000.00"))

    def test_supplier_advance_consumption_reversed_later_keeps_the_past(self):
        invoice = self._purchase_invoice("100000", "PI-B182-1")
        advance = SupplierAdvance.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            treasury_account=self.bank,
            advance_date=self.today - datetime.timedelta(days=25),
            amount=Decimal("60000"),
            status=SupplierAdvance.Status.PARTIALLY_CONSUMED,
        )
        entry = post_journal(
            company=self.company,
            entry_date=self.yesterday,
            description="استهلاك دفعة مقدمة",
            lines=[
                {"account": get_account(self.company, "2000"), "debit": Decimal("60000"), "credit": Decimal("0")},
                {"account": get_account(self.company, "2140"), "debit": Decimal("0"), "credit": Decimal("60000")},
            ],
            created_by=self.user,
        )
        SupplierAdvanceConsumption.objects.create(
            advance=advance,
            invoice=invoice,
            amount=Decimal("60000"),
            consumption_date=self.yesterday,
            journal_entry=entry,
        )
        self.assertEqual(Decimal(ap_aging(self.company, self.yesterday)["total"]), Decimal("40000.00"))
        reverse_journal(entry, created_by=self.user)
        self.assertEqual(Decimal(ap_aging(self.company, self.yesterday)["total"]), Decimal("40000.00"))
        self.assertEqual(Decimal(ap_aging(self.company, self.today)["total"]), Decimal("100000.00"))

    def test_landed_cost_reversed_later_keeps_the_past(self):
        invoice = self._purchase_invoice("100000", "PI-B182-2")
        carrier = create_supplier_with_opening(company=self.company, name="ناقل ١٨٢", opening_balance=0)
        entry = post_journal(
            company=self.company,
            entry_date=self.yesterday,
            description="تكاليف إضافية",
            lines=[
                {"account": get_account(self.company, "1300"), "debit": Decimal("20000"), "credit": Decimal("0")},
                {"account": get_account(self.company, "2000"), "debit": Decimal("0"), "credit": Decimal("20000")},
            ],
            created_by=self.user,
        )
        LandedCostDocument.objects.create(
            company=self.company,
            branch=self.branch,
            purchase_invoice=invoice,
            supplier=carrier,
            document_date=self.yesterday,
            status=LandedCostDocument.Status.POSTED,
            total_amount=Decimal("20000"),
            journal_entry=entry,
        )
        before = ap_aging(self.company, self.yesterday)
        self.assertEqual(Decimal(before["total"]), Decimal("120000.00"))
        reverse_journal(entry, created_by=self.user)
        after_past = ap_aging(self.company, self.yesterday)
        self.assertEqual(Decimal(after_past["total"]), Decimal("120000.00"))
        self.assertEqual(Decimal(ap_aging(self.company, self.today)["total"]), Decimal("100000.00"))
