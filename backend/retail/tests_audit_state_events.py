"""أحداث التدقيق في المبيعات: قرارات وحركات كانت تمرّ بلا أثر.

التغطية السابقة كانت للإنشاء/التعديل من الواجهة والترحيل/العكس/الاعتماد.
المغطّى هنا: تحويل عرض إلى أمر، تحصيل من عميل، رصيد افتتاحي وعكسه،
إغلاق وردية نقطة البيع، وإدخال العدّ الأعمى.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account
from audit.models import AuditLog
from retail.models import (
    OpeningStock,
    PosSession,
    Product,
    SalesInvoice,
    SalesQuotation,
    Stock,
    StockCountLine,
    StockCountSession,
)
from retail.services import (
    close_pos_session,
    create_customer_receipt,
    save_counted_quantities,
    start_count_session,
)
from retail.tests import make_company
from retail.tests_bundle_b import BundleBBase
from treasury.models import TreasuryAccount


def events(company, resource_type, object_id=None):
    qs = AuditLog.objects.filter(company=company, resource_type=resource_type)
    if object_id is not None:
        qs = qs.filter(object_id=object_id)
    return list(qs.order_by("pk"))


class QuotationConvertAuditTests(BundleBBase):
    def test_convert_quotation_to_order_is_logged(self):
        body = {
            "branch": self.branch.pk,
            "customer": self.customer.pk,
            "quotation_date": self.today,
            "valid_until": self.today,
            "lines": [{"product": self.product.pk, "quantity": "3", "unit_price": "100", "tax_rate": "0"}],
        }
        resp = self.client.post("/api/retail/quotations/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        qid = resp.data["id"]
        self.assertEqual(resp.data["number"], f"مسودة #{qid}")  # المسودة بلا رقم
        self.client.post(f"/api/retail/quotations/{qid}/accept/")
        resp = self.client.post(f"/api/retail/quotations/{qid}/convert_to_order/")
        self.assertEqual(resp.status_code, 201, resp.content)

        # حدث التحويل يسجّله مسار الواجهة (log_model_change) — نثبّته هنا حتى
        # لا يختفي بصمت، ومعرّف أمر البيع الهدف داخله.
        rows = [e for e in events(self.company, "sales_quotation", qid) if e.action == "convert"]
        self.assertEqual(len(rows), 1, [(e.action, e.details) for e in events(self.company, "sales_quotation", qid)])
        row = rows[0]
        self.assertEqual(row.user, self.user)
        # الرقم يُمنح عند القبول، فحدث التحويل يحمل الرقم الفعلي لا المسودة.
        self.assertEqual(row.label, SalesQuotation.objects.get(pk=qid).number)
        self.assertEqual(row.details["target"]["resource_type"], "sales_order")
        self.assertEqual(row.details["target"]["object_id"], resp.data["id"])
        self.assertEqual(row.details["to_status"], "CONVERTED")


class CustomerReceiptAuditTests(BundleBBase):
    def test_receipt_is_logged_with_amount_and_allocations(self):
        invoice_data = self._post_invoice(qty="5")
        invoice = SalesInvoice.objects.get(pk=invoice_data["id"])
        receipt = create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.cash,
            amount=Decimal("500"),
            allocations=[{"invoice": invoice.pk, "amount": Decimal("500")}],
            created_by=self.user,
        )

        rows = events(self.company, "customer_receipt", receipt.pk)
        self.assertEqual(len(rows), 1, [e.details for e in rows])
        row = rows[0]
        self.assertEqual(row.action, "create")
        self.assertEqual(row.user, self.user)
        self.assertEqual(row.label, receipt.number)
        self.assertEqual(Decimal(row.details["amount"]), Decimal("500"))
        self.assertEqual(row.details["customer"], self.customer.pk)
        self.assertEqual(row.details["treasury_account"], self.cash.pk)
        self.assertEqual(len(row.details["allocations"]), 1)
        self.assertEqual(row.details["allocations"][0]["invoice"], invoice.pk)
        self.assertEqual(Decimal(row.details["allocations"][0]["amount"]), Decimal("500"))


class OpeningStockAuditTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.product = Product.objects.create(
            company=cls.company, name="صنف", sku="AUD-OP1", purchase_price=Decimal("50"), sale_price=Decimal("80")
        )
        cls.today = str(datetime.date.today())

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def test_create_and_reverse_opening_stock_are_logged(self):
        resp = self.client.post(
            "/api/retail/opening-stock/",
            {
                "branch": self.branch.pk,
                "product": self.product.pk,
                "quantity": "10",
                "unit_cost": "50",
                "opening_date": self.today,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        entry = OpeningStock.objects.get(pk=resp.data["id"])

        created = events(self.company, "opening_stock", entry.pk)
        self.assertEqual([e.action for e in created], ["create"])
        row = created[0]
        self.assertEqual(row.user, self.user)
        self.assertEqual(Decimal(row.details["quantity"]), Decimal("10"))
        self.assertEqual(Decimal(row.details["value"]), Decimal("500.00"))
        self.assertEqual(row.details["journal_entry"], entry.journal_entry.number)

        resp = self.client.post(
            f"/api/retail/opening-stock/{entry.pk}/reverse/",
            {"reason": "خطأ في العدّ الافتتاحي"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        entry.refresh_from_db()
        rows = events(self.company, "opening_stock", entry.pk)
        self.assertEqual([e.action for e in rows], ["create", "reverse"])
        reversal = rows[-1]
        self.assertEqual(reversal.user, self.user)
        self.assertEqual(reversal.details["reason"], "خطأ في العدّ الافتتاحي")
        self.assertEqual(reversal.details["reversal_journal_entry"], entry.reversal_journal_entry.number)


class PosSessionAuditTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.cash = TreasuryAccount.objects.create(
            company=cls.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(cls.company, "1000"),
            current_balance=Decimal("0"),
        )

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.cash.refresh_from_db()

    def test_close_session_logs_expected_counted_and_difference(self):
        session = PosSession.objects.create(
            company=self.company,
            branch=self.branch,
            treasury_account=self.cash,
            opening_balance=Decimal("200"),
        )
        close_pos_session(session, counted_cash=Decimal("185"), closed_by=self.user)

        rows = events(self.company, "pos_session", session.pk)
        self.assertEqual(len(rows), 1, [e.details for e in rows])
        row = rows[0]
        self.assertEqual(row.action, "close")
        self.assertEqual(row.user, self.user)
        self.assertEqual(Decimal(row.details["expected_cash"]), Decimal("200.00"))
        self.assertEqual(Decimal(row.details["counted_cash"]), Decimal("185.00"))
        self.assertEqual(Decimal(row.details["cash_difference"]), Decimal("-15.00"))


class StockCountEntryAuditTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.product = Product.objects.create(
            company=cls.company, name="صنف", sku="AUD-CNT1", purchase_price=Decimal("50"), sale_price=Decimal("80")
        )
        Stock.objects.create(company=cls.company, branch=cls.branch, product=cls.product, quantity=Decimal("10"))

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.product.refresh_from_db()

    def test_blind_count_entry_is_logged_with_actor(self):
        session = StockCountSession.objects.create(
            company=self.company, branch=self.branch, number="CNT-AUD-1", count_date=datetime.date.today()
        )
        line = StockCountLine.objects.create(session=session, product=self.product)
        start_count_session(session, created_by=self.user)
        save_counted_quantities(session, counts=[{"line_id": line.pk, "counted_quantity": "8"}], user=self.user)

        rows = [
            e
            for e in events(self.company, "stock_count_session", session.pk)
            if e.details.get("event") == "blind_count_entered"
        ]
        self.assertEqual(len(rows), 1, [e.details for e in events(self.company, "stock_count_session", session.pk)])
        row = rows[0]
        self.assertEqual(row.user, self.user)
        self.assertEqual(row.label, "CNT-AUD-1")
        self.assertEqual(row.details["lines"], 1)
        self.assertEqual(row.details["counts"], [{"line": line.pk, "counted": "8"}])
