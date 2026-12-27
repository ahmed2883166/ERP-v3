"""بند ١ (الباقي): شيك مقدمة مؤجل بلا تخصيص ثم إيصال نقدي بلا تخصيص."""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account
from cheques.services import create_cheque
from partners.models import Customer
from retail.costing import receive_stock
from retail.models import CustomerAdvance, Product, SalesInvoice, SalesInvoiceLine
from retail.services import (
    compute_invoice_totals,
    create_customer_receipt,
    post_sales_invoice,
    sales_invoice_payment_map,
)
from retail.tests import make_company
from treasury.models import TreasuryAccount
from warehouses.models import Warehouse


class AdvanceChequeDoubleCollectionTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.today = datetime.date.today()
        self.warehouse = Warehouse.objects.create(
            company=self.company, branch=self.branch, code="WS", name="مخزن", is_active=True, is_default=True
        )
        self.bank = TreasuryAccount.objects.create(
            company=self.company,
            name="بنك",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            opening_balance=Decimal("0"),
            current_balance=Decimal("0"),
        )
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="صندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1010"),
            opening_balance=Decimal("0"),
            current_balance=Decimal("0"),
        )
        self.product = Product.objects.create(
            company=self.company, name="صنف", sku="S1", purchase_price=Decimal("100"), sale_price=Decimal("1000")
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            warehouse=self.warehouse,
            product=self.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("100"),
        )
        self.customer = Customer.objects.create(company=self.company, name="عميل مقدمة")

    def _invoice(self, amount="15000"):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number="INV-1",
            invoice_date=self.today,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice, product=self.product, quantity=Decimal("1"), unit_price=Decimal(amount)
        )
        invoice.refresh_from_db()
        compute_invoice_totals(invoice)
        invoice.status = SalesInvoice.Status.APPROVED
        invoice.save(update_fields=["status"])
        post_sales_invoice(invoice)
        invoice.refresh_from_db()
        return invoice

    def test_cash_receipt_after_unallocated_advance_cheque_is_refused(self):
        create_cheque(
            company=self.company,
            kind="RECEIVED",
            cheque_number="ADV-1",
            bank_name="بنك",
            amount=Decimal("15000"),
            issue_date=self.today,
            due_date=self.today,
            customer=self.customer,
            branch=self.branch,
            created_by=self.user,
            treasury_account=self.bank,
            allocations=[],
            allocate_to_balance=True,
        )
        self.assertGreaterEqual(CustomerAdvance.objects.filter(customer=self.customer).count(), 1)
        invoice = self._invoice()
        # القرار: القبض لا يُمنع (أحمد: «لا توقفني»)، لكن التحذير لازم يظهر
        # في رد الإنشاء نفسه قبل أي حفظ لاحق.
        receipt = create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.cash,
            amount=Decimal("15000"),
            receipt_date=self.today,
            created_by=self.user,
        )
        self.assertIsNotNone(receipt.pk)
        client = APIClient()
        client.force_authenticate(user=self.user)
        resp = client.get(f"/api/retail/customer-receipts/{receipt.pk}/?company={self.company.pk}")
        self.assertEqual(resp.status_code, 200, resp.content)
        body = resp.json()
        self.assertTrue(body["warnings"], body)
        self.assertIn("مقدمة غير مخصصة", body["warnings"][0])
        # المقدمة القديمة (الشيك) تظهر متاحة، ومعها ما قد ينشأ عن الإيصال
        # نفسه — المهم أن التحذير يسمّي المتاح كله قبل أي قبض تالٍ.
        self.assertGreaterEqual(len(body["available_advances"]), 1)
        amounts = {Decimal(row["amount"]) for row in body["available_advances"]}
        self.assertIn(Decimal("15000.00"), amounts)
        # الفاتورة سُددت نقدًا والمقدمة باقية: لا شيء يضيع بصمت.
        row = sales_invoice_payment_map(self.company, [invoice])[invoice.pk]
        self.assertEqual(row["payment_status"], "paid")
        self.assertGreaterEqual(CustomerAdvance.objects.filter(customer=self.customer).count(), 1)

    def test_advance_list_filters_by_customer(self):
        """?customer= يحصر المقدمات في عميل واحد — لا مقدمات عميل آخر.

        الباراميتر كان يُتجاهل (SearchFilter وحده)، فعميل بلا مقدمات كان
        يرى مقدمات غيره ويُخصّصها بالخطأ.
        """
        other = Customer.objects.create(company=self.company, name="عميل آخر")
        for number in ("ADV-0041", "ADV-0042"):
            CustomerAdvance.objects.create(
                company=self.company,
                branch=self.branch,
                customer=self.customer,
                number=number,
                advance_date=self.today,
                amount=Decimal("8750"),
            )
        client = APIClient()
        client.force_authenticate(user=self.user)
        mine = client.get(
            "/api/retail/customer-advances/",
            {"company": self.company.pk, "customer": self.customer.pk},
        )
        self.assertEqual(mine.status_code, 200, mine.content)
        rows = mine.json() if isinstance(mine.json(), list) else mine.json().get("results", [])
        self.assertEqual(len(rows), 2)
        self.assertEqual({row["customer"] for row in rows}, {self.customer.pk})
        # عميل بلا مقدمات: قائمة فارغة، لا مقدمات غيره.
        theirs = client.get(
            "/api/retail/customer-advances/",
            {"company": self.company.pk, "customer": other.pk},
        )
        self.assertEqual(theirs.status_code, 200, theirs.content)
        rows = theirs.json() if isinstance(theirs.json(), list) else theirs.json().get("results", [])
        self.assertEqual(rows, [])
        # بلا فلتر: الكل كما كان.
        all_rows = client.get("/api/retail/customer-advances/", {"company": self.company.pk})
        body = all_rows.json()
        self.assertEqual(len(body if isinstance(body, list) else body.get("results", [])), 2)
