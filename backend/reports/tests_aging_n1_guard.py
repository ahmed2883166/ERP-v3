"""حارس N+1 لتقارير الأعمار: عدد الاستعلامات لا ينمو مع عدد الصفوف.

القياس على main قبل الحارس (٢٨/١٢): `ar_aging` ٣٠ استعلامًا، `ap_aging` ٣٢،
`unified_aging` ٦٥ — **ثابتة** عند ٤ صفوف و١٤ صفًا، وعند ٥ فواتير و٢٥ فاتورة
لعميل واحد. يعني لا يوجد استعلام لكل صف؛ المتبقي تكرار لنفس الاستعلام مرتين
أو تلاتة (ownerclaimsettlement ×٢، landedcost ×٣ …) وهو بند تحسين منفصل.

الحارس يثبّت الخاصية المهمة: **لا نمو** مع الصفوف. أي إدخال استعلام داخل
حلقة صفوف في المستقبل يكسره فورًا، وده اللي بيمنع رجوع N+1.
"""

import datetime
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


class AgingQueryGrowthGuard(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.approver = make_approver(self.company, self.branch)
        self.today = datetime.date.today()
        self.product = Product.objects.create(
            company=self.company,
            name="صنف حارس",
            sku="GUARD-1",
            purchase_price=D("50"),
            sale_price=D("100"),
            cost_method="FIFO",
        )
        Stock.objects.create(company=self.company, branch=self.branch, product=self.product, quantity=D("5000"))

    def _customer_invoice(self, index):
        customer = create_customer_with_opening(company=self.company, name=f"عميل {index}", opening_balance=0)
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=customer,
            number=f"GUARD-SI-{index}",
            invoice_date=self.today - datetime.timedelta(days=40 - index),
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice, product=self.product, quantity=D("2"), unit_price=D("100"), tax_rate=D("0")
        )
        submit_sales_invoice(invoice, user=self.user)
        approve_sales_invoice(invoice, user=self.approver)
        post_sales_invoice(invoice, created_by=self.user)

    def _supplier_invoice(self, index):
        supplier = create_supplier_with_opening(company=self.company, name=f"مورد {index}", opening_balance=0)
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=supplier,
            number=f"GUARD-PI-{index}",
            invoice_date=self.today - datetime.timedelta(days=40 - index),
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice, product=self.product, quantity=D("1"), unit_cost=D("50"), tax_rate=D("0")
        )
        post_purchase_invoice(invoice, user=self.user)

    def _count(self, fn):
        with CaptureQueriesContext(connection) as ctx:
            payload = fn()
        return len(ctx.captured_queries), payload

    def test_query_count_does_not_grow_with_rows(self):
        for index in range(4):
            self._customer_invoice(index)
            self._supplier_invoice(index)
        small_ar = self._count(lambda: ar_aging(self.company, self.today))[0]
        small_ap = self._count(lambda: ap_aging(self.company, self.today))[0]
        small_unified = self._count(lambda: unified_aging(self.company, self.today))[0]

        for index in range(4, 14):
            self._customer_invoice(index)
            self._supplier_invoice(index)
        big_ar = self._count(lambda: ar_aging(self.company, self.today))[0]
        big_ap = self._count(lambda: ap_aging(self.company, self.today))[0]
        big_unified = self._count(lambda: unified_aging(self.company, self.today))[0]

        # ٤ صفوف ← ١٤ صفًا: نفس العدد بالحرف. أي استعلام لكل صف يكسر الحارس.
        self.assertLessEqual(big_ar, small_ar, f"ar_aging نما مع الصفوف: {small_ar} ← {big_ar}")
        self.assertLessEqual(big_ap, small_ap, f"ap_aging نما مع الصفوف: {small_ap} ← {big_ap}")
        self.assertLessEqual(
            big_unified, small_unified, f"unified_aging نما مع الصفوف: {small_unified} ← {big_unified}"
        )

    def test_query_count_does_not_grow_with_invoices_per_customer(self):
        customer = create_customer_with_opening(company=self.company, name="عميل عميق", opening_balance=0)

        def invoice(index):
            document = SalesInvoice.objects.create(
                company=self.company,
                branch=self.branch,
                customer=customer,
                number=f"GUARD-DEEP-{index}",
                invoice_date=self.today - datetime.timedelta(days=60 - index),
                payment_method=SalesInvoice.PaymentMethod.CREDIT,
            )
            SalesInvoiceLine.objects.create(
                invoice=document, product=self.product, quantity=D("1"), unit_price=D("100"), tax_rate=D("0")
            )
            submit_sales_invoice(document, user=self.user)
            approve_sales_invoice(document, user=self.approver)
            post_sales_invoice(document, created_by=self.user)

        for index in range(5):
            invoice(index)
        small = self._count(lambda: ar_aging(self.company, self.today))[0]
        for index in range(5, 25):
            invoice(index)
        big = self._count(lambda: ar_aging(self.company, self.today))[0]

        # عمق الصفوف (٢٥ فاتورة لعميل واحد) لا يضيف استعلامًا واحدًا.
        self.assertLessEqual(big, small, f"ar_aging نما مع فواتير العميل: {small} ← {big}")
