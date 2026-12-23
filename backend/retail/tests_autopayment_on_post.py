"""فاتورة مبيعات تُحفظ مسودة لا تُسدد من نفسها، والترحيل لا ينشئ دفعة.

العيب الذي أُبلغ عنه (٢٢/١٢/٢٠٢٦): فاتورة مبيعات تُحفظ مسودة ثم تُرحَّل،
فتظهر «مسدد» والمستحق صفرًا، وينشأ عليها سداد لم يقبضه أحد.

السبب: `payment_method` افتراضه «نقدي» في الموديل والمسلسل وشاشة الإنشاء،
و`_sync_invoice_payments` تُنشئ عند الترحيل دفعة كاملة على حساب الخزينة
المقترح تلقائيًا — فتقرأها `sales_invoice_payment_map` سدادًا كاملًا. وكانت
المسودة نفسها تُعرض بمستحق صفر لأن خريطة السداد تُرجع صفرًا لكل مستند غير
مرحّل.

الإصلاح: الافتراضي «آجل»، والمسودة/المعتمدة غير المرحّلة تُعرض بمستحق =
إجمالي الفاتورة، ودفعة النقد/البنك تُؤرَّخ بتاريخ الفاتورة لا بتاريخ الترحيل.
"""

from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account
from partners.services import create_customer_with_opening
from retail.models import Product, ReceiptAllocation, SalesInvoice, SalesPayment, Stock
from retail.services import create_customer_receipt
from retail.tests import make_company
from treasury.models import TreasuryAccount

INVOICES_URL = "/api/retail/invoices/"


class SalesInvoiceNotSelfSettledTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل الفاتورة", opening_balance=0)
        cls.cash = TreasuryAccount.objects.create(
            company=cls.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(cls.company, "1000"),
            current_balance=Decimal("0"),
        )
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف",
            sku="NS1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
        )
        Stock.objects.create(company=cls.company, branch=cls.branch, product=cls.product, quantity=Decimal("50"))

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _create_invoice(self, **extra):
        body = {
            "company": self.company.pk,
            "branch": self.branch.pk,
            "customer": self.customer.pk,
            "invoice_date": "2026-12-20",
            "lines": [{"product": self.product.pk, "quantity": "2", "price": "100"}],
        }
        body.update(extra)
        resp = self.client.post(INVOICES_URL, body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        return SalesInvoice.objects.get(pk=resp.data["id"])

    def _read(self, invoice):
        return self.client.get(f"{INVOICES_URL}{invoice.pk}/").data

    # ── الحفظ مسودة ─────────────────────────────────────────────────
    def test_draft_save_is_not_paid(self):
        invoice = self._create_invoice()
        self.assertEqual(invoice.status, SalesInvoice.Status.DRAFT)
        self.assertEqual(invoice.payment_method, SalesInvoice.PaymentMethod.CREDIT)
        self.assertFalse(SalesPayment.objects.filter(invoice=invoice).exists())
        data = self._read(invoice)
        self.assertEqual(Decimal(data["paid_amount"]), Decimal("0"))
        self.assertEqual(Decimal(data["remaining_amount"]), invoice.total)
        self.assertNotEqual(data["payment_status"], "paid")

    # ── الترحيل ─────────────────────────────────────────────────────
    def test_posting_draft_creates_no_payment_and_keeps_receivable(self):
        invoice = self._create_invoice()
        resp = self.client.post(f"{INVOICES_URL}{invoice.pk}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, SalesInvoice.Status.POSTED)
        self.assertFalse(SalesPayment.objects.filter(invoice=invoice).exists())
        self.assertFalse(ReceiptAllocation.objects.filter(invoice=invoice).exists())
        data = self._read(invoice)
        self.assertEqual(Decimal(data["paid_amount"]), Decimal("0"))
        self.assertEqual(Decimal(data["remaining_amount"]), invoice.total)
        self.assertEqual(data["payment_status"], "unpaid")
        # القيد: مدين ذمم العملاء 1100 بإجمالي الفاتورة.
        debit_1100 = sum(
            (line.debit for line in invoice.journal_entry.lines.filter(account=get_account(self.company, "1100"))),
            Decimal("0"),
        )
        self.assertEqual(debit_1100, invoice.total)

    # ── تحصيل جزئي بعد الترحيل ──────────────────────────────────────
    def test_partial_receipt_reduces_remaining_by_its_amount(self):
        invoice = self._create_invoice()
        self.client.post(f"{INVOICES_URL}{invoice.pk}/post/", {}, format="json")
        invoice.refresh_from_db()
        create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.cash,
            amount=Decimal("50"),
            receipt_date=invoice.invoice_date,
            created_by=self.user,
        )
        data = self._read(invoice)
        self.assertEqual(Decimal(data["paid_amount"]), Decimal("50"))
        self.assertEqual(Decimal(data["remaining_amount"]), invoice.total - Decimal("50"))
        self.assertEqual(data["payment_status"], "partial")

    # ── النقدي الصريح يبقى كما هو ───────────────────────────────────
    def test_explicit_cash_invoice_records_one_payment_on_invoice_date(self):
        invoice = self._create_invoice(payment_method="CASH", treasury_account=self.cash.pk)
        self.assertFalse(SalesPayment.objects.filter(invoice=invoice).exists())
        resp = self.client.post(f"{INVOICES_URL}{invoice.pk}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        payments = list(SalesPayment.objects.filter(invoice=invoice))
        self.assertEqual(len(payments), 1)
        self.assertEqual(payments[0].amount, invoice.total)
        # تاريخ القبض تاريخ الفاتورة لا تاريخ الترحيل.
        self.assertEqual(payments[0].payment_date, invoice.invoice_date)
        self.assertEqual(self._read(invoice)["payment_status"], "paid")

    # ── النقدي/البنكي يحتاج حساب خزينة صريحًا ───────────────────────
    def test_cash_invoice_without_treasury_is_rejected_on_save(self):
        resp = self.client.post(
            INVOICES_URL,
            {
                "company": self.company.pk,
                "branch": self.branch.pk,
                "customer": self.customer.pk,
                "invoice_date": "2026-12-20",
                "payment_method": "CASH",
                "lines": [{"product": self.product.pk, "quantity": "1", "price": "100"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("حساب خزينة", str(resp.data))
        self.assertFalse(SalesInvoice.objects.filter(customer=self.customer).exists())
