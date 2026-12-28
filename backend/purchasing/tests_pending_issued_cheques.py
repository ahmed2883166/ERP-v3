"""الشيك الصادر غير المحصّل على فاتورة الشراء — تست من البوابة (بند ٤).

الفحص:
١) الفلترة بالحالات: المعلّق/المودع/المستحق/المحصّل جزئيًا يدخلون، والمصفّى
   والمرتد والملغى والموقوف ما يدخلوش.
٢) المبلغ المعلّق = قيمة الورقة ناقص المحصّل منها.
٣) `payment_status` و`paid_amount` ما بيتغيّرش بسبب وجود الشيك (الشيك الصادر
   لا يسدد الذمة إلا عند التحصيل).
٤) `purchase_invoice_payment_map` بيعمل **استعلامًا واحدًا** للشيكات مهما كان
   عدد الفواتير — مفيش استعلام لكل فاتورة.
"""

import datetime
from decimal import Decimal

from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient

from cheques.models import Cheque
from core.services import create_fiscal_year
from partners.services import create_supplier_with_opening
from purchasing.models import PurchaseInvoice
from purchasing.services import purchase_invoice_payment_map
from purchasing.tests_dec26_followup import make_company
from retail.models import Product


class PendingIssuedChequesOnInvoiceTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        create_fiscal_year(self.company, 2026)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.supplier = create_supplier_with_opening(company=self.company, name="مورّد", opening_balance=0)
        self.product = Product.objects.create(
            company=self.company,
            name="صنف",
            sku="PUR-1",
            purchase_price=Decimal("200"),
            sale_price=Decimal("300"),
        )
        self.today = datetime.date(2026, 3, 10)

    def _posted_invoice(self, unit_cost="200"):
        body = {
            "branch": self.branch.pk,
            "supplier": self.supplier.pk,
            "invoice_date": str(self.today),
            "lines": [{"product": self.product.pk, "quantity": "1", "unit_cost": unit_cost, "tax_rate": "0"}],
        }
        resp = self.client.post("/api/purchasing/invoices/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice_id = resp.data["id"]
        resp = self.client.post(f"/api/purchasing/invoices/{invoice_id}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        return PurchaseInvoice.objects.get(pk=invoice_id)

    def _cheque(self, invoice, status, amount, collected="0", number="C-1"):
        return Cheque.objects.create(
            company=self.company,
            branch=self.branch,
            kind=Cheque.Kind.ISSUED,
            cheque_number=number,
            bank_name="البنك الأهلي المصري",
            amount=Decimal(amount),
            collected_amount=Decimal(collected),
            issue_date=self.today,
            due_date=self.today + datetime.timedelta(days=30),
            supplier=self.supplier,
            related_invoice_id=invoice.pk,
            related_invoice_number=invoice.number,
            currency=self.company.currency,
            status=status,
        )

    def _payment_row(self, invoice):
        return purchase_invoice_payment_map(self.company, [invoice])[invoice.pk]

    def test_pending_amount_is_face_value_minus_collected_for_the_four_open_statuses(self):
        invoice = self._posted_invoice()
        self._cheque(invoice, "PENDING", "100", number="C-1")
        self._cheque(invoice, "UNDER_COLLECTION", "100", number="C-2")
        self._cheque(invoice, "DUE", "200", number="C-3")
        # محصّل جزئيًا: المعلّق هو الباقي لا قيمة الورقة.
        self._cheque(invoice, "PARTIAL", "200", collected="120", number="C-4")

        row = self._payment_row(invoice)

        self.assertEqual(row["pending_cheque_amount"], Decimal("480.00"))  # 100 + 100 + 200 + 80
        self.assertEqual(
            sorted(cheque["number"] for cheque in row["pending_cheques"]),
            ["C-1", "C-2", "C-3", "C-4"],
        )
        partial = next(cheque for cheque in row["pending_cheques"] if cheque["number"] == "C-4")
        self.assertEqual(partial["amount"], Decimal("80.00"))

    def test_closed_and_dead_statuses_are_excluded(self):
        invoice = self._posted_invoice()
        self._cheque(invoice, "CLEARED", "200", collected="200", number="C-CLR")
        self._cheque(invoice, "BOUNCED", "200", number="C-BNC")
        self._cheque(invoice, "CANCELLED", "200", number="C-CAN")
        self._cheque(invoice, "STOPPED", "200", number="C-STP")

        row = self._payment_row(invoice)

        self.assertEqual(row["pending_cheque_amount"], Decimal("0"))
        self.assertEqual(row["pending_cheques"], [])

    def test_payment_status_and_paid_amount_do_not_move(self):
        invoice = self._posted_invoice()
        before = self._payment_row(invoice)

        self._cheque(invoice, "PENDING", "200", number="C-1")
        after = self._payment_row(invoice)

        self.assertEqual(after["pending_cheque_amount"], Decimal("200.00"))
        # الشيك الصادر لا يسدد الذمة إلا عند التحصيل: نفس الحالة ونفس المدفوع.
        self.assertEqual(after["payment_status"], before["payment_status"])
        self.assertEqual(after["paid_amount"], before["paid_amount"])
        self.assertEqual(after["remaining_amount"], before["remaining_amount"])

    def test_received_cheque_on_the_same_invoice_is_ignored(self):
        invoice = self._posted_invoice()
        self._cheque(invoice, "PENDING", "200", number="R-1").kind = Cheque.Kind.RECEIVED
        Cheque.objects.filter(cheque_number="R-1").update(kind=Cheque.Kind.RECEIVED)

        row = self._payment_row(invoice)

        self.assertEqual(row["pending_cheque_amount"], Decimal("0"))
        self.assertEqual(row["pending_cheques"], [])

    def test_cheque_query_count_does_not_grow_with_the_number_of_invoices(self):
        single = self._posted_invoice()
        self._cheque(single, "PENDING", "200", number="C-1")
        with CaptureQueriesContext(connection) as one:
            purchase_invoice_payment_map(self.company, [single])

        invoices = [single]
        for index in range(6):
            extra = self._posted_invoice()
            self._cheque(extra, "PENDING", "200", number=f"CX-{index}")
            invoices.append(extra)

        with CaptureQueriesContext(connection) as many:
            result = purchase_invoice_payment_map(self.company, invoices)

        cheque_queries_one = [q["sql"] for q in one.captured_queries if "cheques_cheque" in q["sql"]]
        cheque_queries_many = [q["sql"] for q in many.captured_queries if "cheques_cheque" in q["sql"]]
        # استعلام واحد للشيكات في الحالتين — لا استعلام لكل فاتورة.
        self.assertEqual(len(cheque_queries_one), 1, cheque_queries_one)
        self.assertEqual(len(cheque_queries_many), 1, cheque_queries_many)
        self.assertEqual(result[single.pk]["pending_cheque_amount"], Decimal("200.00"))
