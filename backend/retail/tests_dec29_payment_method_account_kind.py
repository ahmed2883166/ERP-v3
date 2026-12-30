"""طريقة الدفع تتبع نوع حساب الخزينة — نقطة البيع.

القاعدة: «نقدي» على صندوق نقدي، و«بنكي» على حساب بنكي، في كل سطر دفع
وفي الدفعات المختلطة كذلك (لا تُتخطى). الرفض يسمّي الطريقة والحساب،
ويرجع ٤٠٠ تحت مفتاح `payments` في الـAPI.

قبل الإصلاح: سطر بنكي على درج النقدية كان يمر (الحارس القديم يفحص
«نقدي داخل الدرج» فقط)، وسطر الدفعات المختلطة لم يُفحص نوعه أصلًا.
الحاصل: الدفعة تُقيَّد بنكًا والنقد يدخل الدرج — والفرق يظهر في مطابقة
إغلاق الوردية بعد شهور لا وقت البيع.
"""

from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account
from partners.services import create_customer_with_opening
from retail.models import Product, SalesInvoice, Stock
from retail.services import pos_sale
from retail.tests import make_company
from treasury.models import TreasuryAccount

POS_SALE_URL = "/api/retail/pos-sale/"
POS_SESSIONS_URL = "/api/retail/pos-sessions/"


class PosPaymentAccountKindTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل نقطة بيع", opening_balance=0)
        cls.cash = TreasuryAccount.objects.create(
            company=cls.company,
            name="درج الكاشير",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(cls.company, "1000"),
            current_balance=Decimal("500"),
        )
        cls.cash2 = TreasuryAccount.objects.create(
            company=cls.company,
            name="درج فرع آخر",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(cls.company, "1000"),
            current_balance=Decimal("0"),
        )
        cls.bank = TreasuryAccount.objects.create(
            company=cls.company,
            name="البنك الأهلي",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(cls.company, "1010"),
            current_balance=Decimal("0"),
        )
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف نقطة بيع",
            sku="POSK1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
        )
        Stock.objects.create(
            company=cls.company,
            branch=cls.branch,
            product=cls.product,
            quantity=Decimal("20"),
        )

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        resp = self.client.post(
            POS_SESSIONS_URL,
            {"branch": self.branch.pk, "treasury_account": self.cash.pk, "opening_balance": "500"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)

    def _body(self, **overrides):
        body = {
            "branch": self.branch.pk,
            "customer": self.customer.pk,
            "items": [{"product": self.product.pk, "quantity": "2"}],
        }
        body.update(overrides)
        return body

    def _no_invoice(self):
        return not SalesInvoice.objects.filter(customer=self.customer).exists()

    # ── الـAPI: الرفض تحت مفتاح payments ─────────────────────────────
    def test_api_rejects_a_mismatched_payment_under_the_payments_key(self):
        """سطر نقدي على حساب بنكي في دفعة مختلطة: ٤٠٠ تحت payments."""
        resp = self.client.post(
            POS_SALE_URL,
            self._body(
                payment_method="MIXED",
                payments=[
                    {"treasury_account": self.cash.pk, "method": "CASH", "amount": "100"},
                    {"treasury_account": self.bank.pk, "method": "CASH", "amount": "100"},
                ],
            ),
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("payments", resp.data)
        message = str(resp.data["payments"])
        # الرسالة تسمّي الطريقة والحساب معًا.
        self.assertIn("نقدي", message)
        self.assertIn("البنك الأهلي", message)
        self.assertTrue(self._no_invoice())

    def test_api_rejects_cash_line_on_another_cash_account(self):
        """نقد خارج درج الجلسة: ٤٠٠ تحت payments من حارس الخدمة."""
        resp = self.client.post(
            POS_SALE_URL,
            self._body(
                payment_method="MIXED",
                payments=[
                    {"treasury_account": self.cash2.pk, "method": "CASH", "amount": "100"},
                    {"treasury_account": self.bank.pk, "method": "BANK", "amount": "100"},
                ],
            ),
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("payments", resp.data)
        self.assertIn("خزينة الجلسة", str(resp.data["payments"]))
        self.assertTrue(self._no_invoice())

    def test_api_rejects_bank_sale_on_the_cash_drawer(self):
        """فاتورة «بنكي» على درج الجلسة النقدي مرفوضة قبل الترحيل."""
        resp = self.client.post(
            POS_SALE_URL,
            self._body(
                payment_method="BANK",
                treasury_account=self.cash.pk,
                payments=[{"treasury_account": self.cash.pk, "method": "BANK", "amount": "200"}],
            ),
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("payments", resp.data)
        self.assertIn("بنكي", str(resp.data["payments"]))
        self.assertIn("درج الكاشير", str(resp.data["payments"]))
        self.assertTrue(self._no_invoice())

    def test_api_rejects_cash_sale_on_a_bank_account(self):
        resp = self.client.post(
            POS_SALE_URL,
            self._body(
                payment_method="CASH",
                treasury_account=self.bank.pk,
                payments=[{"treasury_account": self.bank.pk, "method": "CASH", "amount": "200"}],
            ),
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("payments", resp.data)
        self.assertIn("نقدي", str(resp.data["payments"]))
        self.assertTrue(self._no_invoice())

    def test_api_accepts_mixed_payment_when_each_line_matches_its_account(self):
        """الانحدار: نقدي على الدرج وبنكي على البنك يمر كما كان."""
        resp = self.client.post(
            POS_SALE_URL,
            self._body(
                payment_method="MIXED",
                payments=[
                    {"treasury_account": self.cash.pk, "method": "CASH", "amount": "120"},
                    {"treasury_account": self.bank.pk, "method": "BANK", "amount": "80"},
                ],
            ),
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice = SalesInvoice.objects.get(pk=resp.data["id"])
        self.assertEqual(invoice.payment_method, SalesInvoice.PaymentMethod.MIXED)

    # ── طبقة الخدمة (مستدعٍ لا يمر بالمسلسل) ────────────────────────
    def _sale(self, **overrides):
        payload = {
            "company": self.company,
            "branch": self.branch,
            "items": [{"product": self.product, "quantity": Decimal("2")}],
            "customer": self.customer,
            "created_by": self.user,
        }
        payload.update(overrides)
        return pos_sale(**payload)

    def test_service_rejects_bank_line_on_the_cash_drawer(self):
        from retail.payment_guards import PaymentLineError

        with self.assertRaises(PaymentLineError) as ctx:
            self._sale(
                payment_method=SalesInvoice.PaymentMethod.MIXED,
                payments=[
                    {"treasury_account": self.cash, "method": "CASH", "amount": Decimal("100")},
                    {"treasury_account": self.cash, "method": "BANK", "amount": Decimal("100")},
                ],
            )
        self.assertIn("بنكي", str(ctx.exception))
        self.assertIn("درج الكاشير", str(ctx.exception))
        self.assertTrue(self._no_invoice())

    def test_service_rejects_bank_invoice_on_the_cash_drawer(self):
        with self.assertRaises(ValueError) as ctx:
            self._sale(
                payment_method=SalesInvoice.PaymentMethod.BANK,
                treasury_account=self.cash,
                payments=[{"treasury_account": self.cash, "method": "BANK", "amount": Decimal("200")}],
            )
        self.assertIn("بنكي", str(ctx.exception))
        self.assertTrue(self._no_invoice())
