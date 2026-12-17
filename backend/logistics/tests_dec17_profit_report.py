"""تقرير ربح البوليصة: الإيراد والتكلفة بإشارة الدفتر الصحيحة.

قيد فاتورة البوليصة يُقيّد الإيراد في 4xxx دائنًا، وقيد إثبات التكلفة
يُقيّدها في 5xxx/6xxx مدينًا. قراءة القيد بـ(مدين − دائن) بلا قلب إشارة
الإيراد تُظهر إيرادًا سالبًا وربحًا سالبًا رغم أن الدفتر سليم.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account, post_journal
from partners.services import create_customer_with_opening, create_supplier_with_opening
from purchasing.tests import make_company
from retail.models import Product, SalesInvoice, SalesInvoiceLine
from retail.services import post_sales_invoice

from .models import Waybill
from .services import waybill_profit_report

DAY = datetime.date(2026, 5, 4)


class WaybillProfitReportTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.customer = create_customer_with_opening(company=self.company, name="عميل نقل", opening_balance=0)
        self.owner = create_supplier_with_opening(company=self.company, name="صاحب عربية", opening_balance=0)
        self.product = Product.objects.create(
            company=self.company,
            name="نقل",
            sku="TR-1",
            purchase_price=Decimal("0"),
            sale_price=Decimal("10000"),
            cost_method="FIFO",
            is_service=True,
        )
        self.invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number="INV-TR-1",
            invoice_date=DAY,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
        )
        SalesInvoiceLine.objects.create(
            invoice=self.invoice,
            product=self.product,
            quantity=Decimal("1"),
            unit_price=Decimal("10000"),
            tax_rate=Decimal("0"),
        )
        post_sales_invoice(self.invoice, created_by=self.user)
        self.invoice.refresh_from_db()
        self.waybill = Waybill.objects.create(
            company=self.company,
            branch=self.branch,
            number="WB-1",
            shipper=self.customer,
            owner=self.owner,
            origin="طنطا",
            destination="الإسكندرية",
            pickup_date=DAY,
            client_price=Decimal("10000"),
            owner_price=Decimal("6000"),
            profit_amount=Decimal("4000"),
            status=Waybill.Status.INVOICED,
            sales_invoice=self.invoice,
        )

    def _cost_entry(self):
        return post_journal(
            company=self.company,
            branch=self.branch,
            entry_date=DAY,
            description="إثبات تكلفة البوليصة",
            lines=[
                {"account": get_account(self.company, "6100"), "debit": Decimal("6000"), "credit": Decimal("0")},
                {"account": get_account(self.company, "2100"), "debit": Decimal("0"), "credit": Decimal("6000")},
            ],
            created_by=self.user,
            source_type="waybill_cost",
            source_id=str(self.waybill.pk),
        )

    def test_revenue_and_cost_are_positive_from_the_ledger(self):
        entry = self._cost_entry()
        self.waybill.cost_recognition_journal = entry
        self.waybill.save(update_fields=["cost_recognition_journal"])

        report = waybill_profit_report(self.company)
        row = next(r for r in report["rows"] if r["id"] == self.waybill.pk)

        self.assertEqual(Decimal(row["ledger_revenue"]), Decimal("10000.00"))
        self.assertEqual(Decimal(row["ledger_cost"]), Decimal("6000.00"))
        self.assertEqual(Decimal(row["ledger_profit"]), Decimal("4000.00"))
        self.assertEqual(Decimal(report["totals"]["ledger_revenue"]), Decimal("10000.00"))
        self.assertEqual(Decimal(report["totals"]["ledger_cost"]), Decimal("6000.00"))
        self.assertEqual(Decimal(report["totals"]["ledger_profit"]), Decimal("4000.00"))
