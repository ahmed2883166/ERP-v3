"""زائد مرتجع البيع عن رصيد العميل: دفعة مقدمة مستندية (2140) عند اختيارها.

مرتجع على فاتورة مسدّدة (أو مسدّدة جزئيًا) يزيد عن المستحق: الخيار القائم
يقيّد الزائد رصيدًا دائنًا على 1100، والخيار الجديد (excess_to_customer_advance)
يقيّده التزام مقدمة على 2140 **بمستند CustomerAdvance** يظهر في شاشة الدفعات
المقدمة ويُخصَّص ويُردّ كأي مقدمة — لا التزام في الدفاتر بلا مستند تشغيلي.
"""

import datetime
from decimal import Decimal

from django.db.models import Sum
from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import JournalLine
from accounting.services import get_account
from partners.services import create_customer_with_opening
from retail.models import CustomerAdvance, Product, SalesInvoice, Stock
from retail.services import allocate_customer_advance, refund_customer_advance
from retail.tests import make_approver, make_company, submit_and_approve_invoice
from treasury.models import TreasuryAccount


def gl_balance(company, code):
    """رصيد الحساب مدينًا موجبًا من سطور القيود (الأصل + العكس)."""
    agg = JournalLine.objects.filter(entry__company=company, account__code=code).aggregate(
        d=Sum("debit"), c=Sum("credit")
    )
    return (agg["d"] or Decimal("0")) - (agg["c"] or Decimal("0"))


class SalesReturnExcessToAdvanceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.approver = make_approver(cls.company, cls.branch)
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل زائد مرتجع", opening_balance=0)
        cls.cash = TreasuryAccount.objects.create(
            company=cls.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(cls.company, "1000"),
            current_balance=Decimal("10000"),
            branch=cls.branch,
        )
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف أ",
            sku="A1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
        )
        Stock.objects.create(company=cls.company, branch=cls.branch, product=cls.product, quantity=Decimal("10"))
        cls.today = str(datetime.date.today())

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.cash.refresh_from_db()

    # ------------------------------------------------------------ أدوات
    def _post_invoice(self, qty="2"):
        body = {
            "branch": self.branch.pk,
            "customer": self.customer.pk,
            "payment_method": "CREDIT",
            "invoice_date": self.today,
            "lines": [{"product": self.product.pk, "quantity": qty, "unit_price": "100", "tax_rate": "0"}],
        }
        resp = self.client.post("/api/retail/invoices/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        submit_and_approve_invoice(self.client, resp.data["id"], self.approver)
        self.client.force_authenticate(user=self.user)
        resp = self.client.post(f"/api/retail/invoices/{resp.data['id']}/post/")
        self.assertEqual(resp.status_code, 200, resp.content)
        return SalesInvoice.objects.get(pk=resp.data["id"])

    def _collect(self, invoice, amount):
        """تحصيل كامل ذمة الفاتورة (توزيع تلقائي على أقدم فاتورة آجلة)."""
        resp = self.client.post(
            "/api/retail/customer-receipts/",
            {
                "branch": self.branch.pk,
                "customer": self.customer.pk,
                "treasury_account": self.cash.pk,
                "receipt_date": self.today,
                "amount": amount,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data

    def _draft_return(self, invoice, qty="1"):
        resp = self.client.post(
            "/api/retail/returns/",
            {
                "branch": self.branch.pk,
                "customer": self.customer.pk,
                "sales_invoice": invoice.pk,
                "return_date": self.today,
                "lines": [
                    {
                        "product": self.product.pk,
                        "invoice_line": invoice.lines.first().pk,
                        "quantity": qty,
                        "unit_price": "100",
                        "tax_rate": "0",
                    }
                ],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data

    def _overpaid_scenario(self):
        """فاتورة 200 محصّلة بالكامل، ثم مرتجع 100 — أي زائد 100 فوق المستحق."""
        invoice = self._post_invoice(qty="2")
        self._collect(invoice, "200")
        return invoice

    # ------------------------------------------------------------ الاختبارات
    def test_return_excess_posts_to_2140_with_document_when_option_on(self):
        """الخيار مفعّل: الزائد التزام مقدمة 2140 بمستنده، و1100 ينتهي صفرًا."""
        invoice = self._overpaid_scenario()
        draft = self._draft_return(invoice, qty="1")
        # المعاينة التي تعرضها الشاشة قبل الترحيل: الزائد 100.
        detail = self.client.get(f"/api/retail/returns/{draft['id']}/?company={self.company.pk}")
        self.assertEqual(detail.status_code, 200, detail.content)
        self.assertEqual(Decimal(str(detail.data["excess_to_advance_amount"])), Decimal("100.00"))
        resp = self.client.post(
            f"/api/retail/returns/{draft['id']}/post/",
            {"excess_to_customer_advance": True},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        # 1100: فاتورة 200 مدين، تحصيل 200 دائن، والمرتجع لا يمسها ⇒ صفر.
        self.assertEqual(gl_balance(self.company, "1100"), Decimal("0"))
        # الزائد 100 دائن على 2140.
        self.assertEqual(gl_balance(self.company, "2140"), Decimal("-100.00"))
        advance = CustomerAdvance.objects.get(company=self.company, source_sales_return_id=draft["id"])
        self.assertEqual(advance.amount, Decimal("100.00"))
        self.assertEqual(advance.customer_id, self.customer.pk)
        self.assertEqual(advance.branch_id, self.branch.pk)
        self.assertIsNone(advance.treasury_account_id)
        self.assertEqual(advance.status, CustomerAdvance.Status.OPEN)
        self.assertEqual(advance.remaining_amount, Decimal("100.00"))

    def test_return_excess_keeps_credit_balance_when_option_not_sent(self):
        """بلا الحقل: السلوك القائم — 100 دائن على 1100 وبلا مستند مقدمة."""
        invoice = self._overpaid_scenario()
        draft = self._draft_return(invoice, qty="1")
        resp = self.client.post(f"/api/retail/returns/{draft['id']}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(gl_balance(self.company, "1100"), Decimal("-100.00"))
        self.assertEqual(gl_balance(self.company, "2140"), Decimal("0"))
        self.assertFalse(CustomerAdvance.objects.filter(source_sales_return_id=draft["id"]).exists())

    def test_advance_is_allocated_and_refunded_and_2140_nets_to_zero(self):
        """المستند الناتج يُخصَّص ويُردّ كأي مقدمة، و2140 يصفر بعد الثلاثة."""
        invoice = self._overpaid_scenario()
        draft = self._draft_return(invoice, qty="1")
        resp = self.client.post(
            f"/api/retail/returns/{draft['id']}/post/",
            {"excess_to_customer_advance": True},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        advance = CustomerAdvance.objects.get(company=self.company, source_sales_return_id=draft["id"])
        # قفل التخصيص التلقائي: الاختبار يقيس التخصيص اليدوي وحده (وإلا استهلك
        # ترحيل الفاتورة التالية المقدمة كلها تلقائيًا قبل وصول التخصيص اليدوي).
        advance.lock_auto_allocation = True
        advance.save(update_fields=["lock_auto_allocation"])
        # فاتورة آجلة جديدة 60: يخصَّص عليها 60 من المقدمة (مدين 2140 / دائن 1100).
        second = self._post_invoice(qty="0.6")
        allocate_customer_advance(advance, invoice=second, amount=Decimal("60"), created_by=self.user)
        # والباقي 40 يُردّ نقدًا من الصندوق (مدين 2140 / دائن الخزينة).
        refund_customer_advance(advance, amount=Decimal("40"), treasury_account=self.cash, created_by=self.user)
        advance.refresh_from_db()
        self.assertEqual(advance.allocated_amount, Decimal("60.00"))
        self.assertEqual(advance.refunded_amount, Decimal("40.00"))
        self.assertEqual(advance.remaining_amount, Decimal("0.00"))
        # 2140: +100 دائن (المرتجع) − 60 (تخصيص) − 40 (رد) = صفر.
        self.assertEqual(gl_balance(self.company, "2140"), Decimal("0"))
        # 1100: 200 فاتورة أولى − 200 تحصيل + 60 فاتورة ثانية − 60 تخصيص = صفر.
        self.assertEqual(gl_balance(self.company, "1100"), Decimal("0"))

    def test_reversing_the_return_reverses_its_advance(self):
        """عكس المرتجع يعكس سلفته: لا تبقى مقدمة مفتوحة بلا التزام تحتها."""
        invoice = self._overpaid_scenario()
        draft = self._draft_return(invoice, qty="1")
        self.client.post(
            f"/api/retail/returns/{draft['id']}/post/",
            {"excess_to_customer_advance": True},
            format="json",
        )
        resp = self.client.post(
            f"/api/retail/returns/{draft['id']}/reverse/",
            {"reason": "اختبار العكس"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        advance = CustomerAdvance.objects.get(company=self.company, source_sales_return_id=draft["id"])
        self.assertEqual(advance.status, CustomerAdvance.Status.REVERSED)
        self.assertEqual(gl_balance(self.company, "2140"), Decimal("0"))
