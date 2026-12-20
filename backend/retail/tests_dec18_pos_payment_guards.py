"""M-040: دفعات الدفع المختلط في نقطة البيع محروسة النوع والحساب.

قبل الإصلاح:
- `PosPaymentSerializer.method` نص حر → أي نص يُخزَّن في `SalesPayment.method`.
- الحساب غير مطلوب → سطر بلا حساب يمر من المسلسل ثم يسقط في الخدمة (500).
- `MIXED` بلا سطور دفعات يمرّ، فتخرج فاتورة مختلطة بلا أي دفعة.
- حساب مكرر يفتح سطرين على الخزينة نفسها.
- سطر دفعة يخالف طريقة الفاتورة أو حسابها يُتجاهل صامتًا.

الإصلاح: حارس في المسلسل (400 برسائل عربية) وحارس مقابل في الخدمة
(ValueError → 400 من الواجهة) يغطي أي مستدعٍ لا يمر بالمسلسل.

ملاحظة مقصودة: شاشة البيع (`frontend/src/pages/Pos.tsx`) ترسل سطر دفعة
مع النقدي والبنكي كذلك، والخدمة تعيد بناء دفعة النقد/البنك عند الترحيل
(`_sync_invoice_payments`). لذلك لا يُرفض السطر في النقدي/البنكي، بل
يُشترط أن يطابق طريقة الفاتورة وحساب خزينتها بدل تجاهله صامتًا.
"""

from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account
from partners.services import create_customer_with_opening
from retail.models import Product, SalesInvoice, SalesPayment, Stock
from retail.services import pos_sale
from retail.tests import make_company
from treasury.models import TreasuryAccount

POS_SALE_URL = "/api/retail/pos-sale/"
POS_SESSIONS_URL = "/api/retail/pos-sessions/"


class PosMixedPaymentGuardTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل نقطة بيع", opening_balance=0)
        cls.cash = TreasuryAccount.objects.create(
            company=cls.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(cls.company, "1000"),
            current_balance=Decimal("500"),
        )
        cls.bank = TreasuryAccount.objects.create(
            company=cls.company,
            name="البنك",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(cls.company, "1010"),
            current_balance=Decimal("0"),
        )
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف نقطة بيع",
            sku="POS1",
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

    # ── المختلط ────────────────────────────────────────────────────
    def test_unknown_payment_method_rejected(self):
        resp = self.client.post(
            POS_SALE_URL,
            self._body(
                payment_method="MIXED",
                payments=[{"treasury_account": self.cash.pk, "method": "CARD", "amount": "200"}],
            ),
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("طريقة الدفعة", str(resp.data))
        self.assertTrue(self._no_invoice())

    def test_payment_line_without_treasury_account_rejected(self):
        resp = self.client.post(
            POS_SALE_URL,
            self._body(payment_method="MIXED", payments=[{"method": "CASH", "amount": "200"}]),
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("حساب خزينة", str(resp.data))
        self.assertTrue(self._no_invoice())

    def test_mixed_without_payments_rejected(self):
        resp = self.client.post(POS_SALE_URL, self._body(payment_method="MIXED"), format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("سطر دفعة", str(resp.data))
        self.assertTrue(self._no_invoice())

    def test_duplicate_treasury_account_rejected(self):
        resp = self.client.post(
            POS_SALE_URL,
            self._body(
                payment_method="MIXED",
                payments=[
                    {"treasury_account": self.cash.pk, "method": "CASH", "amount": "100"},
                    {"treasury_account": self.cash.pk, "method": "CASH", "amount": "100"},
                ],
            ),
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("مكرر", str(resp.data))
        self.assertTrue(self._no_invoice())

    def test_valid_mixed_sale_posts_two_payments(self):
        """الانحدار: بيع مختلط صحيح (120 نقدي + 80 بنكي) يمر كما كان."""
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
        self.assertEqual(Decimal(resp.data["total"]), Decimal("200.00"))
        rows = SalesPayment.objects.filter(invoice=invoice).order_by("method")
        self.assertEqual([row.method for row in rows], ["BANK", "CASH"])

    # ── النقدي/البنكي: سطر الدفعة يُطابق الفاتورة ولا يُتجاهل متناقضًا ──
    def test_cash_sale_with_matching_payment_line_passes(self):
        """شاشة البيع ترسل سطر دفعة نقدي مع الفاتورة النقدية — يمر كما هو."""
        resp = self.client.post(
            POS_SALE_URL,
            self._body(
                payment_method="CASH",
                treasury_account=self.cash.pk,
                payments=[{"treasury_account": self.cash.pk, "method": "CASH", "amount": "200"}],
            ),
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice = SalesInvoice.objects.get(pk=resp.data["id"])
        self.assertEqual(invoice.payment_method, SalesInvoice.PaymentMethod.CASH)
        self.assertEqual(invoice.treasury_account_id, self.cash.pk)

    def test_bank_sale_with_matching_payment_line_passes(self):
        """البنكي بسطر مطابق يمر: نفس عقد النقدي (سطر الدفعة يطابق الفاتورة)."""
        resp = self.client.post(
            POS_SALE_URL,
            self._body(
                payment_method="BANK",
                treasury_account=self.bank.pk,
                payments=[{"treasury_account": self.bank.pk, "method": "BANK", "amount": "200"}],
            ),
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice = SalesInvoice.objects.get(pk=resp.data["id"])
        self.assertEqual(invoice.payment_method, SalesInvoice.PaymentMethod.BANK)
        self.assertEqual(invoice.treasury_account_id, self.bank.pk)

    def test_payment_line_without_method_rejected(self):
        """سطر دفعة بلا طريقة صريحة يُرفض بدل أن يُحسب نقديًا بصمت."""
        resp = self.client.post(
            POS_SALE_URL,
            self._body(
                payment_method="MIXED",
                payments=[{"treasury_account": self.cash.pk, "amount": "200"}],
            ),
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("طريقة", str(resp.data))

    def test_cash_sale_rejects_payment_line_with_other_method(self):
        resp = self.client.post(
            POS_SALE_URL,
            self._body(
                payment_method="CASH",
                treasury_account=self.cash.pk,
                payments=[{"treasury_account": self.bank.pk, "method": "BANK", "amount": "200"}],
            ),
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("تخالف", str(resp.data))
        self.assertTrue(self._no_invoice())

    def test_cash_sale_rejects_payment_line_on_other_account(self):
        resp = self.client.post(
            POS_SALE_URL,
            self._body(
                payment_method="CASH",
                treasury_account=self.cash.pk,
                payments=[{"treasury_account": self.bank.pk, "method": "CASH", "amount": "200"}],
            ),
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("يخالف حساب خزينة", str(resp.data))
        self.assertTrue(self._no_invoice())

    # ── طبقة الخدمة (مستدعٍ لا يمر بالمسلسل) ──────────────────────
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

    def test_service_rejects_mixed_without_payments(self):
        with self.assertRaises(ValueError) as ctx:
            self._sale(payment_method=SalesInvoice.PaymentMethod.MIXED)
        self.assertIn("سطر دفعة", str(ctx.exception))
        self.assertTrue(self._no_invoice())

    def test_service_rejects_unknown_payment_method(self):
        with self.assertRaises(ValueError) as ctx:
            self._sale(
                payment_method=SalesInvoice.PaymentMethod.MIXED,
                payments=[{"treasury_account": self.cash, "method": "CARD", "amount": Decimal("200")}],
            )
        self.assertIn("طريقة الدفعة", str(ctx.exception))
        self.assertTrue(self._no_invoice())

    def test_service_rejects_duplicate_treasury_account(self):
        with self.assertRaises(ValueError) as ctx:
            self._sale(
                payment_method=SalesInvoice.PaymentMethod.MIXED,
                payments=[
                    {"treasury_account": self.cash, "method": "CASH", "amount": Decimal("100")},
                    {"treasury_account": self.cash, "method": "CASH", "amount": Decimal("100")},
                ],
            )
        self.assertIn("مكرر", str(ctx.exception))
        self.assertTrue(self._no_invoice())

    def test_service_rejects_payment_line_contradicting_invoice_method(self):
        with self.assertRaises(ValueError) as ctx:
            self._sale(
                payment_method=SalesInvoice.PaymentMethod.CASH,
                treasury_account=self.cash,
                payments=[{"treasury_account": self.bank, "method": "BANK", "amount": Decimal("200")}],
            )
        self.assertIn("تخالف", str(ctx.exception))
        self.assertTrue(self._no_invoice())

    def test_service_accepts_cash_sale_with_matching_payment_line(self):
        invoice = self._sale(
            payment_method=SalesInvoice.PaymentMethod.CASH,
            treasury_account=self.cash,
            payments=[{"treasury_account": self.cash, "method": "CASH", "amount": Decimal("200")}],
        )
        self.assertEqual(invoice.payment_method, SalesInvoice.PaymentMethod.CASH)
        self.assertEqual(invoice.treasury_account_id, self.cash.pk)
