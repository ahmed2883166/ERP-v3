"""ربحية النشاط: فاتورة البيع تُنسب لنشاطها لا لسلة التجزئة.

مراجعة ٢٦ ديسمبر (بند متوسط في الربط المجمع): كل فواتير البيع مصدرها
`sales_invoice`، فكانت فاتورة دورة خدمات أو بيع عربية أو بيع شحنة تقع كلها
في سلة «التجزئة» بينما تكلفتها المباشرة تقع في سلة نشاطها — فهامش النشاطين
مشوّه (تجزئة 2020 = 320,000 منها 3,000 خدمات و260,000 عربية و35,000 خارجي).
والتجارة الخارجية كانت بلا سلة أصلًا فتقع «غير مُوزَّعة».

الإصلاح: التقرير يقرأ مستند الفاتورة (أمر خدمة/دورة اشتراك، بوليصة، بيع
شحنة، عربية) فينسب إيرادها وتكلفتها لنشاطها، وأُضيفت سلة تجارة خارجية.
"""

import datetime
from decimal import Decimal

from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext

from accounting.services import get_account, get_or_create_account, post_journal
from partners.services import create_customer_with_opening, create_supplier_with_opening
from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine
from purchasing.services import post_purchase_invoice
from purchasing.tests import make_company
from reports.services import activity_profitability
from retail.models import Product, SalesInvoice, SalesInvoiceLine
from retail.services import approve_sales_invoice, post_sales_invoice, submit_sales_invoice
from retail.tests import make_approver
from services.models import ServiceOrder
from treasury.models import TreasuryAccount


class ActivityInvoiceAttributionTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.approver = make_approver(self.company, self.branch)
        self.customer = create_customer_with_opening(company=self.company, name="عميل مشترك", opening_balance=0)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("100000"),
        )
        self.product = Product.objects.create(
            company=self.company,
            name="صنف",
            sku="ATTR-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("300"),
            cost_method="FIFO",
        )
        supplier = create_supplier_with_opening(company=self.company, name="مورد", opening_balance=0)
        purchase = PurchaseInvoice.objects.create(
            company=self.company, branch=self.branch, supplier=supplier, number="PI-ATTR", invoice_date=self.day
        )
        PurchaseInvoiceLine.objects.create(
            invoice=purchase,
            product=self.product,
            quantity=Decimal("100"),
            unit_cost=Decimal("50"),
            tax_rate=Decimal("0"),
        )
        post_purchase_invoice(purchase, user=self.user)

    @property
    def day(self):
        return datetime.date.today()

    def _invoice(self, qty="10", price="300", number="INV-ATTR"):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number=number,
            invoice_date=self.day,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal(qty),
            unit_price=Decimal(price),
            tax_rate=Decimal("0"),
        )
        submit_sales_invoice(invoice, user=self.user)
        approve_sales_invoice(invoice, user=self.approver)
        post_sales_invoice(invoice, created_by=self.user)
        return invoice

    def _payload(self):
        return activity_profitability(self.company, self.day, self.day)

    def _rows(self):
        return {row["activity"]: row for row in self._payload()["rows"]}

    def test_service_invoice_revenue_and_cost_land_in_services(self):
        invoice = self._invoice(qty="10", price="300", number="INV-SVC")
        ServiceOrder.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            title="أمر خدمة على الفاتورة",
            sales_invoice=invoice,
        )

        rows = self._rows()
        self.assertIn("services", rows, "فاتورة أمر الخدمة يجب أن تظهر في سلة الخدمات")
        self.assertEqual(Decimal(rows["services"]["revenue"]), Decimal("3000.00"))
        self.assertEqual(Decimal(rows["services"]["direct_cost"]), Decimal("500.00"), "تكلفة البيع تتبع نشاط الفاتورة")
        self.assertEqual(Decimal(rows["services"]["gross_profit"]), Decimal("2500.00"))
        self.assertNotIn("retail", rows, "لا يبقى إيراد خدمة في سلة التجزئة")

    def test_unlinked_invoice_stays_in_retail(self):
        self._invoice(qty="4", price="300", number="INV-RET")

        rows = self._rows()
        self.assertEqual(Decimal(rows["retail"]["revenue"]), Decimal("1200.00"))
        self.assertNotIn("services", rows)

    def test_foreigntrade_has_its_own_bucket(self):
        post_journal(
            company=self.company,
            entry_date=self.day,
            description="بيع شحنة",
            lines=[
                {"account": self.cash.account, "debit": Decimal("700"), "credit": Decimal("0")},
                {
                    "account": get_or_create_account(self.company, "4000"),
                    "debit": Decimal("0"),
                    "credit": Decimal("700"),
                },
            ],
            source_type="foreigntrade_shipment",
            created_by=self.user,
            confirm_negative_treasury=True,
        )
        post_journal(
            company=self.company,
            entry_date=self.day,
            description="جمارك الشحنة",
            lines=[
                {
                    "account": get_or_create_account(self.company, "6300"),
                    "debit": Decimal("200"),
                    "credit": Decimal("0"),
                },
                {"account": self.cash.account, "debit": Decimal("0"), "credit": Decimal("200")},
            ],
            source_type="foreigntrade_customs",
            created_by=self.user,
            confirm_negative_treasury=True,
        )

        payload = self._payload()
        rows = {row["activity"]: row for row in payload["rows"]}
        self.assertIn("foreigntrade", rows, "التجارة الخارجية تحتاج سلة مستقلة")
        self.assertEqual(Decimal(rows["foreigntrade"]["revenue"]), Decimal("700.00"))
        self.assertEqual(Decimal(rows["foreigntrade"]["direct_cost"]), Decimal("200.00"))
        self.assertEqual(Decimal(payload["unallocated"]["revenue"]), Decimal("0.00"))
        self.assertEqual(Decimal(payload["unallocated"]["direct_cost"]), Decimal("0.00"))

    def test_query_count_stays_bounded_with_invoice_links(self):
        invoice = self._invoice(qty="10", price="300", number="INV-QC")
        ServiceOrder.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            title="أمر خدمة",
            sales_invoice=invoice,
        )
        with CaptureQueriesContext(connection) as ctx:
            self._payload()
        self.assertLessEqual(len(ctx.captured_queries), 45, "ربط الفواتير بنشاطها أضاف استعلامات غير محدودة")

    def test_reconciliation_stays_zero_with_mixed_activities(self):
        invoice = self._invoice(qty="10", price="300", number="INV-MIX")
        ServiceOrder.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            title="أمر خدمة",
            sales_invoice=invoice,
        )
        post_journal(
            company=self.company,
            entry_date=self.day,
            description="مصروف إداري",
            lines=[
                {
                    "account": get_or_create_account(self.company, "6000"),
                    "debit": Decimal("75"),
                    "credit": Decimal("0"),
                },
                {"account": self.cash.account, "debit": Decimal("0"), "credit": Decimal("75")},
            ],
            source_type="journal_entry",
            created_by=self.user,
            confirm_negative_treasury=True,
        )

        reconciliation = self._payload()["reconciliation"]
        self.assertEqual(Decimal(reconciliation["difference"]), Decimal("0"))
        self.assertTrue(reconciliation["reconciled"])
