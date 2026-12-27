"""قياس N+1 في تقارير الأعمار: عدد الاستعلامات مقابل عدد الصفوف.

ملف قياس مؤقت — يطبع [perf] أرقامه الفعلية في سجل التشغيل ويجمع
الاستعلامات المتكررة بنصّها ليُعرف مصدر النمو.
"""

import datetime
import re
from collections import Counter
from decimal import Decimal

from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext

from partners.services import create_customer_with_opening, create_supplier_with_opening
from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine
from purchasing.services import post_purchase_invoice
from purchasing.tests import make_company
from reports.services import ap_aging, ar_aging, unified_aging
from retail.models import Product, SalesInvoice, SalesInvoiceLine, Stock
from retail.services import approve_sales_invoice, post_sales_invoice, submit_sales_invoice
from retail.tests import make_approver

D = Decimal


def _norm(sql):
    """نص الاستعلام بلا قيم — لتجميع المتكرر."""
    return re.sub(r"\s+", " ", sql)[:110]


class AgingN1Measurement(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.approver = make_approver(self.company, self.branch)
        self.today = datetime.date.today()
        self.product = Product.objects.create(
            company=self.company,
            name="صنف قياس",
            sku="PERF-1",
            purchase_price=D("50"),
            sale_price=D("100"),
            cost_method="FIFO",
        )
        Stock.objects.create(company=self.company, branch=self.branch, product=self.product, quantity=D("5000"))

    def _customer_invoice(self, i):
        customer = create_customer_with_opening(company=self.company, name=f"عميل {i}", opening_balance=0)
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=customer,
            number=f"PERF-INV-{i}",
            invoice_date=self.today - datetime.timedelta(days=40 - i),
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice, product=self.product, quantity=D("2"), unit_price=D("100"), tax_rate=D("0")
        )
        submit_sales_invoice(invoice, user=self.user)
        approve_sales_invoice(invoice, user=self.approver)
        post_sales_invoice(invoice, created_by=self.user)

    def _supplier_invoice(self, i):
        supplier = create_supplier_with_opening(company=self.company, name=f"مورد {i}", opening_balance=0)
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=supplier,
            number=f"PERF-PI-{i}",
            invoice_date=self.today - datetime.timedelta(days=40 - i),
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice, product=self.product, quantity=D("1"), unit_cost=D("50"), tax_rate=D("0")
        )
        post_purchase_invoice(invoice, user=self.user)

    def _measure(self, label, fn, detail=""):
        with CaptureQueriesContext(connection) as ctx:
            payload = fn()
        counts = Counter(_norm(q["sql"]) for q in ctx.captured_queries)
        print(f"\n[perf] {label}: {len(ctx.captured_queries)} queries {detail}")
        for sql, n in counts.most_common(4):
            if n > 1:
                print(f"[perf]   x{n} {sql}")
        return payload, len(ctx.captured_queries)

    def test_aging_query_growth(self):
        for i in range(4):
            self._customer_invoice(i)
            self._supplier_invoice(i)
        small_ar = self._measure("ar_aging n=4", lambda: ar_aging(self.company, self.today), "rows=4")
        small_ap = self._measure("ap_aging n=4", lambda: ap_aging(self.company, self.today), "rows=4")
        small_ua = self._measure("unified_aging n=4", lambda: unified_aging(self.company, self.today), "rows=4")

        for i in range(4, 14):
            self._customer_invoice(i)
            self._supplier_invoice(i)
        big_ar = self._measure("ar_aging n=14", lambda: ar_aging(self.company, self.today), "rows=14")
        big_ap = self._measure("ap_aging n=14", lambda: ap_aging(self.company, self.today), "rows=14")
        big_ua = self._measure("unified_aging n=14", lambda: unified_aging(self.company, self.today), "rows=14")

        print(
            f"\n[perf] growth ar {small_ar[1]}->{big_ar[1]}, ap {small_ap[1]}->{big_ap[1]}, "
            f"ua {small_ua[1]}->{big_ua[1]}"
        )


class AgingDepthN1Measurement(AgingN1Measurement):
    """النمو مع عدد الفواتير لكل عميل واحد (عمق الصفوف لا عرضها)."""

    def _invoice_for(self, customer, i):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=customer,
            number=f"PERF-DEEP-{i}",
            invoice_date=self.today - datetime.timedelta(days=60 - i),
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice, product=self.product, quantity=D("1"), unit_price=D("100"), tax_rate=D("0")
        )
        submit_sales_invoice(invoice, user=self.user)
        approve_sales_invoice(invoice, user=self.approver)
        post_sales_invoice(invoice, created_by=self.user)

    def test_ar_aging_depth(self):
        customer = create_customer_with_opening(company=self.company, name="عميل عميق", opening_balance=0)
        for i in range(5):
            self._invoice_for(customer, i)
        self._measure("ar_aging invoices=5", lambda: ar_aging(self.company, self.today), "one customer")
        for i in range(5, 25):
            self._invoice_for(customer, i)
        self._measure("ar_aging invoices=25", lambda: ar_aging(self.company, self.today), "one customer")
