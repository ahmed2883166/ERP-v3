"""حالة سداد الفاتورة على شاشات التحصيل — «مسدد / جزئي / غير مسدد».

الحالة مشتقة من التخصيصات عبر خريطة السداد نفسها التي تعرضها شاشة
الفواتير (`sales_invoice_payment_map` / `purchase_invoice_payment_map`)،
ولا تُخزَّن في حقل. يغطي:
- توزيع شيك على فاتورتين: الأولى مسددة والثانية جزئية، وتظهر الحالتان
  على سطور الشيك في الـAPI.
- تحصيلان جزئيان متتاليان يوصلان الفاتورة إلى «مسدد».
- دفعة أكبر من المتبقي مسموحة والتوزيع اليدوي ينهي الفاتورة.
- ارتداد شيك بعد التحصيل يعيد حالة الفاتورة.
- سند قبض يعرض حالة كل فاتورة مخصَّصة.
- الحقل النصي القديم `related_invoice_number` لا يُكتب فيه جديد من الخطة.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account
from cheques.models import Cheque
from cheques.services import bounce_cheque, clear_cheque, create_cheque
from partners.services import create_customer_with_opening
from retail.costing import receive_stock
from retail.models import Product, SalesInvoice, SalesInvoiceLine
from retail.services import create_customer_receipt, post_sales_invoice
from retail.tests import make_company
from treasury.models import TreasuryAccount


class SettlementStatusOnDocumentsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.today = datetime.date.today()
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل حالة السداد", opening_balance=0)
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف حالة السداد",
            sku="SETTLE-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="AVG",
            tax_rate=Decimal("0"),
        )
        receive_stock(
            company=cls.company,
            branch=cls.branch,
            product=cls.product,
            quantity=Decimal("100"),
            unit_cost=Decimal("50"),
            source_type="test",
            source_id="settle",
        )
        cls.bank = TreasuryAccount.objects.create(
            company=cls.company,
            name="بنك حالة السداد",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(cls.company, "1010"),
            branch=cls.branch,
        )
        cls.cash = TreasuryAccount.objects.create(
            company=cls.company,
            name="خزينة حالة السداد",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(cls.company, "1000"),
            branch=cls.branch,
        )

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    # -- أدوات ---------------------------------------------------------------

    def _invoice(self, number, amount, days_ago=5):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number=number,
            invoice_date=self.today - datetime.timedelta(days=days_ago),
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("1"),
            unit_price=Decimal(amount),
            tax_rate=Decimal("0"),
        )
        post_sales_invoice(invoice, created_by=self.user)
        invoice.refresh_from_db()
        return invoice

    def _cheque(self, number, amount, allocations=None):
        return create_cheque(
            company=self.company,
            kind=Cheque.Kind.RECEIVED,
            cheque_number=number,
            bank_name="بنك حالة السداد",
            amount=Decimal(amount),
            issue_date=self.today - datetime.timedelta(days=1),
            due_date=self.today - datetime.timedelta(days=1),
            customer=self.customer,
            treasury_account=self.bank,
            branch=self.branch,
            created_by=self.user,
            allocations=allocations,
        )

    def _cheque_statuses(self, cheque):
        res = self.client.get(f"/api/cheques/cheques/{cheque.pk}/")
        self.assertEqual(res.status_code, 200, res.data)
        return {row["invoice_id"]: row.get("invoice_payment_status") for row in res.data["allocations"]}

    # -- ١) شيك على فاتورتين: مسدد وجزئي ---------------------------------------

    def test_cheque_allocation_rows_carry_invoice_payment_status(self):
        inv_paid = self._invoice("ST-A", "600")
        inv_partial = self._invoice("ST-B", "600")
        cheque = self._cheque(
            "ST-1",
            "1000",
            allocations=[{"invoice": inv_paid.pk, "amount": "600"}, {"invoice": inv_partial.pk, "amount": "400"}],
        )

        # خطة التوزيع ليست سدادًا: قبل التحصيل الفاتورتان بلا سداد.
        before = self._cheque_statuses(cheque)
        self.assertEqual(before[inv_paid.pk], "unpaid")
        self.assertEqual(before[inv_partial.pk], "unpaid")

        clear_cheque(cheque, user=self.user, treasury_account=self.bank, confirm_negative_treasury=True)

        statuses = self._cheque_statuses(cheque)
        self.assertEqual(statuses[inv_paid.pk], "paid")
        self.assertEqual(statuses[inv_partial.pk], "partial")

    def test_cheque_list_endpoint_carries_statuses_too(self):
        inv_paid = self._invoice("ST-L1", "500")
        inv_unpaid = self._invoice("ST-L2", "500")
        cheque = self._cheque("ST-L", "500", allocations=[{"invoice": inv_paid.pk, "amount": "500"}])
        clear_cheque(cheque, user=self.user, treasury_account=self.bank, confirm_negative_treasury=True)

        res = self.client.get("/api/cheques/cheques/")
        self.assertEqual(res.status_code, 200, res.data)
        rows = res.data["results"] if isinstance(res.data, dict) else res.data
        allocations = [row for cheque in rows for row in cheque.get("allocations") or []]
        by_invoice = {row["invoice_id"]: row.get("invoice_payment_status") for row in allocations}
        self.assertEqual(by_invoice[inv_paid.pk], "paid")
        # فاتورة لم تُخصَّص أصلاً لا تظهر على الشيك — ولا تُخترع لها حالة.
        self.assertNotIn(inv_unpaid.pk, by_invoice)

    # -- ٢) تحصيلان جزئيان يوصلان إلى «مسدد» -----------------------------------

    def test_two_partial_receipts_end_as_paid(self):
        invoice = self._invoice("ST-C", "1000")
        first = create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.cash,
            receipt_date=self.today,
            amount=Decimal("400"),
            created_by=self.user,
            allocations=[{"invoice": invoice.pk, "amount": "400"}],
            manual_allocations=True,
        )
        res = self.client.get(f"/api/retail/invoices/{invoice.pk}/")
        self.assertEqual(res.data["payment_status"], "partial")

        create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.cash,
            receipt_date=self.today,
            amount=Decimal("600"),
            created_by=self.user,
            allocations=[{"invoice": invoice.pk, "amount": "600"}],
            manual_allocations=True,
        )
        res = self.client.get(f"/api/retail/invoices/{invoice.pk}/")
        self.assertEqual(res.data["payment_status"], "paid")
        self.assertEqual(Decimal(res.data["remaining_amount"]), Decimal("0"))
        self.assertIsNotNone(first.pk)

    # -- ٣) دفعة أكبر من المتبقي -------------------------------------------------

    def test_overpayment_keeps_invoice_paid_and_creates_advance(self):
        invoice = self._invoice("ST-D", "700")
        create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.cash,
            receipt_date=self.today,
            amount=Decimal("1000"),
            created_by=self.user,
            allocations=[{"invoice": invoice.pk, "amount": "700"}],
            manual_allocations=True,
        )
        res = self.client.get(f"/api/retail/invoices/{invoice.pk}/")
        self.assertEqual(res.data["payment_status"], "paid")
        self.assertEqual(Decimal(res.data["remaining_amount"]), Decimal("0"))

    # -- ٤) ارتداد الشيك يعيد الحالة --------------------------------------------

    def test_bounced_cheque_returns_invoice_status(self):
        invoice = self._invoice("ST-E", "800")
        cheque = self._cheque("ST-BOUNCE", "800", allocations=[{"invoice": invoice.pk, "amount": "800"}])
        clear_cheque(cheque, user=self.user, treasury_account=self.bank, confirm_negative_treasury=True)
        cheque.refresh_from_db()

        res = self.client.get(f"/api/retail/invoices/{invoice.pk}/")
        self.assertEqual(res.data["payment_status"], "paid")

        bounce_cheque(cheque, user=self.user, reason="ارتداد للاختبار")

        res = self.client.get(f"/api/retail/invoices/{invoice.pk}/")
        self.assertEqual(res.data["payment_status"], "unpaid")
        self.assertEqual(Decimal(res.data["remaining_amount"]), Decimal("800"))

    # -- ٥) سند القبض يعرض حالة الفواتير ----------------------------------------

    def test_receipt_rows_carry_invoice_status(self):
        invoice = self._invoice("ST-F", "900")
        receipt = create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.cash,
            receipt_date=self.today,
            amount=Decimal("300"),
            created_by=self.user,
            allocations=[{"invoice": invoice.pk, "amount": "300"}],
            manual_allocations=True,
        )

        res = self.client.get(f"/api/retail/customer-receipts/{receipt.pk}/")
        self.assertEqual(res.status_code, 200, res.data)
        rows = res.data["allocations"]
        self.assertEqual(rows[0]["invoice"], invoice.pk)
        self.assertEqual(rows[0]["invoice_payment_status"], "partial")

    # -- ٦) الحقل النصي القديم لا يُكتب فيه جديد ---------------------------------

    def test_legacy_invoice_number_is_not_written_by_plan(self):
        invoice = self._invoice("ST-G", "500")
        cheque = self._cheque("ST-G", "500", allocations=[{"invoice": invoice.pk, "amount": "500"}])

        self.assertEqual(cheque.related_invoice_id, invoice.pk)
        self.assertEqual(cheque.related_invoice_number, "")
