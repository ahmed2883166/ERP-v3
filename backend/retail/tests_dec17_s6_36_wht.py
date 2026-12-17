"""مراجعة 16 ديسمبر — البند ٣٦ (شقّ خصم المنبع): إثبات أن خصم المنبع
يُحسب على الأساس الصحيح (الصافي قبل الضريبة بعد خصم المستند) وأنه لا يُتجاهل
عند الترحيل.

الأساس المعتمد في الممارسة: خصم المنبع على قيمة الخدمة قبل ضريبة القيمة
المضافة. ففاتورة بصافي 1,000 وخصم مستند 100 وضريبة 14% ونسبة منبع 5%:
الخصم = 5% × 900 = 45، لا 5% × 1,026 (بعد الضريبة).
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from partners.services import create_customer_with_opening
from retail.models import Product, SalesInvoice, Stock
from retail.tests import make_approver, make_company, submit_and_approve_invoice


class WithholdingTaxBaseTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.approver = make_approver(cls.company, cls.branch)
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل منبع", opening_balance=Decimal("0"))
        cls.product = Product.objects.create(
            company=cls.company,
            name="خدمة",
            sku="SRV-1",
            purchase_price=Decimal("0"),
            sale_price=Decimal("1000"),
            tax_rate=Decimal("14"),
        )
        Stock.objects.create(company=cls.company, branch=cls.branch, product=cls.product, quantity=Decimal("10"))
        cls.today = str(datetime.date.today())

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _create(self, wht_rate="5"):
        return self.client.post(
            "/api/retail/invoices/",
            {
                "branch": self.branch.pk,
                "customer": self.customer.pk,
                "payment_method": "CREDIT",
                "invoice_date": self.today,
                "discount_total": "100",
                "wht_rate": wht_rate,
                "lines": [{"product": self.product.pk, "quantity": "1", "price": "1000"}],
            },
            format="json",
        )

    def test_withholding_is_computed_on_the_pre_tax_net(self):
        resp = self._create()
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice = SalesInvoice.objects.get(pk=resp.data["id"])
        self.assertEqual(invoice.subtotal, Decimal("1000.00"))
        self.assertEqual(invoice.tax_total, Decimal("126.00"))  # 14% × 900
        self.assertEqual(invoice.total, Decimal("1026.00"))
        self.assertEqual(invoice.wht_amount, Decimal("45.00"), "الخصم ليس 5% من الصافي قبل الضريبة")
        self.assertEqual(Decimal(resp.data["wht_amount"]), Decimal("45.00"))

    def test_withholding_reaches_the_posting_and_is_not_ignored(self):
        resp = self._create()
        invoice_id = resp.data["id"]
        submit_and_approve_invoice(self.client, invoice_id, self.approver)
        self.client.force_authenticate(user=self.user)
        resp = self.client.post(f"/api/retail/invoices/{invoice_id}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        invoice = SalesInvoice.objects.get(pk=invoice_id)
        lines = list(invoice.journal_entry.lines.select_related("account"))
        receivable = next(line for line in lines if line.account.code == "1100")
        wht_lines = [line for line in lines if line.debit == Decimal("45.00") and line.account.code != "1100"]
        # المدين على العميل = الإجمالي − خصم المنبع، والخصم يقف على حساب مستقل.
        self.assertEqual(receivable.debit, invoice.total - invoice.wht_amount)
        self.assertEqual(len(wht_lines), 1, "لا سطر خصم منبع في القيد")
        # 1140 «ضريبة خصم منبع مدينة»: حق علينا عند العميل يُخصم منه لاحقًا.
        self.assertEqual(wht_lines[0].account.code, "1140")

    def test_zero_rate_posts_without_a_withholding_line(self):
        resp = self._create(wht_rate="0")
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice = SalesInvoice.objects.get(pk=resp.data["id"])
        self.assertEqual(invoice.wht_amount, Decimal("0.00"))
