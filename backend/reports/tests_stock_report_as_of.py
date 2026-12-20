"""تقرير المخزون بتاريخ: رصيد تاريخ ماضٍ لا رصيد اليوم (بند ٢٠٢).

تقرير المخزون كان يقرأ صفوف المخزون كما هي اليوم مهما طُلب منه تاريخ:
`?as_of=2026-06-30` يرجع كمية وقيمة اليوم، فيُقرأ تقرير فترة ماضية
بأرقام لم تكن موجودة فيها — وهذا يخالف دفتر الحركة الذي يعيد بناء
الرصيد على تاريخه.

الشرط هنا: مجموع التقرير في تاريخ = كمية وقيمة الحركات حتى ذلك
التاريخ، بطريقة تكلفة الصنف (FIFO/AVG)، ويطابق دفتر الحركة على نفس
التاريخ. وبتاريخ اليوم يبقى مطابقًا لرصيد المخزون الحالي.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from partners.services import create_customer_with_opening, create_supplier_with_opening
from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine
from purchasing.services import post_purchase_invoice
from reports.services import stock_ledger, stock_report
from retail.models import Product, SalesInvoice, SalesInvoiceLine
from retail.services import post_sales_invoice
from retail.tests import make_company
from warehouses.models import Warehouse


class StockReportAsOfTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد", opening_balance=0)
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل", opening_balance=0)
        cls.today = datetime.date.today()
        cls.d_receive_1 = cls.today - datetime.timedelta(days=12)
        cls.d_receive_2 = cls.today - datetime.timedelta(days=8)
        cls.d_sale = cls.today - datetime.timedelta(days=3)
        cls.warehouse = Warehouse.objects.create(
            company=cls.company, branch=cls.branch, code="ASOF", name="مخزن التاريخ", is_default=True
        )
        cls.fifo = Product.objects.create(
            company=cls.company,
            name="صنف FIFO",
            sku="ASOF-FIFO",
            purchase_price=Decimal("50"),
            sale_price=Decimal("90"),
            cost_method="FIFO",
            tax_rate=Decimal("0"),
        )
        cls.avg = Product.objects.create(
            company=cls.company,
            name="صنف متوسط",
            sku="ASOF-AVG",
            purchase_price=Decimal("50"),
            sale_price=Decimal("90"),
            cost_method="AVG",
            tax_rate=Decimal("0"),
        )
        cls._receive(cls.fifo, Decimal("10"), Decimal("50"), cls.d_receive_1)
        cls._receive(cls.fifo, Decimal("10"), Decimal("70"), cls.d_receive_2)
        cls._receive(cls.avg, Decimal("10"), Decimal("50"), cls.d_receive_1)
        cls._receive(cls.avg, Decimal("10"), Decimal("70"), cls.d_receive_2)
        cls._sell(cls.fifo, Decimal("4"), cls.d_sale)
        cls._sell(cls.avg, Decimal("4"), cls.d_sale)

    @classmethod
    def _receive(cls, product, quantity, unit_cost, on_date):
        invoice = PurchaseInvoice.objects.create(
            company=cls.company, branch=cls.branch, supplier=cls.supplier, invoice_date=on_date
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice, product=product, quantity=quantity, unit_cost=unit_cost, tax_rate=Decimal("0")
        )
        post_purchase_invoice(invoice, cls.user)

    @classmethod
    def _sell(cls, product, quantity, on_date):
        invoice = SalesInvoice.objects.create(
            company=cls.company,
            branch=cls.branch,
            customer=cls.customer,
            invoice_date=on_date,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice, product=product, quantity=quantity, unit_price=Decimal("90"), tax_rate=Decimal("0")
        )
        post_sales_invoice(invoice, created_by=cls.user)

    def _totals_by_product(self, report):
        totals = {}
        for row in report["rows"]:
            key = row["product_id"]
            totals.setdefault(key, [Decimal("0"), Decimal("0")])
            totals[key][0] += Decimal(row["quantity"])
            totals[key][1] += Decimal(row["value"] or "0")
        return totals

    def test_report_at_past_date_reads_that_date_balance(self):
        before_second_receipt = stock_report(self.company, self.branch.pk, as_of=self.d_receive_1)
        self.assertEqual(before_second_receipt["as_of"], str(self.d_receive_1))
        totals = self._totals_by_product(before_second_receipt)
        # يوم الاستلام الأول: ١٠ × ٥٠ فقط — لا استلام ولا بيع لاحق.
        self.assertEqual(totals[self.fifo.pk], [Decimal("10"), Decimal("500")])
        self.assertEqual(totals[self.avg.pk], [Decimal("10"), Decimal("500")])

    def test_report_between_receipts_and_sale_uses_layers_of_that_date(self):
        report = stock_report(self.company, self.branch.pk, as_of=self.d_receive_2)
        totals = self._totals_by_product(report)
        # بعد الاستلامين وقبل البيع: ٢٠ وحدة بقيمة الطبقات ٥٠٠ + ٧٠٠.
        self.assertEqual(totals[self.fifo.pk], [Decimal("20"), Decimal("1200")])
        # متوسط ٦٠ × ٢٠.
        self.assertEqual(totals[self.avg.pk], [Decimal("20"), Decimal("1200")])

    def test_report_today_matches_current_stock(self):
        today_report = stock_report(self.company, self.branch.pk)
        self.assertIsNone(today_report["as_of"])
        totals = self._totals_by_product(today_report)
        # FIFO: بيع ٤ من الطبقة الأولى ٤×٥٠ = ٢٠٠ ⇒ ١٦ وحدة بقيمة ١٠٠٠.
        self.assertEqual(totals[self.fifo.pk], [Decimal("16"), Decimal("1000")])
        # AVG: متوسط ٦٠ ⇒ ١٦×٦٠ = ٩٦٠.
        self.assertEqual(totals[self.avg.pk], [Decimal("16"), Decimal("960")])
        self.assertEqual(
            Decimal(today_report["total_value"]),
            Decimal("1960"),
        )

    def test_report_at_past_date_matches_ledger_valuation(self):
        for as_of in (self.d_receive_1, self.d_receive_2, self.d_sale):
            report = stock_report(self.company, self.branch.pk, as_of=as_of)
            ledger = stock_ledger(self.company, date_to=as_of, branch=self.branch, page_size=None)
            ledger_totals = {}
            for row in ledger["valuation"]:
                ledger_totals.setdefault(row["product_id"], [Decimal("0"), Decimal("0")])
                ledger_totals[row["product_id"]][0] += Decimal(row["quantity"])
                ledger_totals[row["product_id"]][1] += Decimal(row["cost_value"])
            self.assertEqual(
                self._totals_by_product(report),
                ledger_totals,
                f"تقرير المخزون بتاريخ {as_of} يخالف تقييم دفتر الحركة",
            )

    def test_api_accepts_as_of_and_returns_that_date(self):
        client = APIClient()
        client.force_authenticate(user=self.user)
        past = client.get(f"/api/reports/stock/?as_of={self.d_receive_1}")
        self.assertEqual(past.status_code, 200, past.content[:300])
        payload = past.json()
        self.assertEqual(payload["as_of"], str(self.d_receive_1))
        self.assertEqual(Decimal(payload["total_value"]), Decimal("1000"))

        today = client.get("/api/reports/stock/")
        self.assertEqual(today.status_code, 200)
        self.assertIsNone(today.json()["as_of"])
        self.assertEqual(Decimal(today.json()["total_value"]), Decimal("1960"))

    def test_api_rejects_bad_as_of(self):
        client = APIClient()
        client.force_authenticate(user=self.user)
        resp = client.get("/api/reports/stock/?as_of=2026-13-45")
        self.assertEqual(resp.status_code, 400)
