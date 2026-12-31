"""قائمة الأسعار المحلولة تُحفظ على مستند البيع (فاتورة/مرتجع) — بند قوائم الأسعار #2.

العيب: `SalesInvoiceSerializer` كان يسعّر البنود من قائمة أسعار العميل ثم
يحفظ الفاتورة بـ `price_list = NULL` لأن الحقل كان يُملأ فقط حين ترسله
الشاشة صراحةً؛ والمرتجع لم يكن يحمل الحقل أصلًا. فلا أثر على المستند يوضّح
أي قائمة طبّقت السعر، ويُعاد الحلّ من جديد عند كل تعديل.

الإصلاح (الجديد فقط، بلا أثر رجعي):
- الفاتورة تحفظ القائمة التي سعّرت بنودها فعلًا (أو قائمة خصم الإجمالي حين
  لم يسعّر أي بند منها)، وتبقى فارغة إن لم تلمس أي قائمة سعرًا ولا خصمًا.
- المرتجع يحمل حقل `price_list` ويورّثه من فاتورة البيع التي بُني عليها؛
  المرتجع المستقل بأسعار مُدخلة يدويًا يبقى بلا قائمة.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account
from partners.services import create_customer_with_opening
from price_lists.models import PriceList, PriceListLine
from retail.models import Product, SalesInvoice, SalesReturn, Stock
from retail.services import pos_sale
from retail.tests import make_company
from treasury.models import TreasuryAccount

INVOICES_URL = "/api/retail/invoices/"
RETURNS_URL = "/api/retail/returns/"
TODAY = str(datetime.date.today())


class PriceListReferenceOnDocumentTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل بقائمة", opening_balance=0)
        cls.other_customer = create_customer_with_opening(company=cls.company, name="عميل بلا قائمة", opening_balance=0)
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف بسعر قائمة",
            sku="PL-DOC-1",
            purchase_price=Decimal("40"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        # قائمة خاصة بالعميل (ليست الافتراضية) — حلّها يأتي من قائمة الشريك،
        # وهي الحالة التي كان المستند يخرج منها بلا مرجع.
        cls.partner_list = PriceList.objects.create(
            company=cls.company, name="قائمة العميل", kind="SALE", customer=cls.customer
        )
        PriceListLine.objects.create(
            price_list=cls.partner_list,
            product=cls.product,
            min_quantity=Decimal("1"),
            price=Decimal("80"),
        )
        # قائمة للعميل الآخر بلا بند لهذا الصنف: سارية لكنها لم تسعّره.
        cls.empty_list = PriceList.objects.create(
            company=cls.company, name="قائمة بلا بنود", kind="SALE", customer=cls.other_customer
        )

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _invoice(self, customer, quantity="1"):
        return self.client.post(
            INVOICES_URL,
            {
                "company": self.company.pk,
                "branch": self.branch.pk,
                "customer": customer.pk,
                "invoice_date": TODAY,
                "payment_method": "CREDIT",
                "lines": [{"product": self.product.pk, "quantity": quantity}],
            },
            format="json",
        )

    def _return(self, *, customer, unit_price, invoice=None, invoice_line=None):
        line = {"product": self.product.pk, "quantity": "1", "unit_price": unit_price, "tax_rate": "0"}
        if invoice_line is not None:
            line["invoice_line"] = invoice_line.pk
        body = {
            "company": self.company.pk,
            "branch": self.branch.pk,
            "customer": customer.pk,
            "return_date": TODAY,
            "lines": [line],
        }
        if invoice is not None:
            body["sales_invoice"] = invoice.pk
        return self.client.post(RETURNS_URL, body, format="json")

    # ------------------------------------------------------------ الفاتورة
    def test_new_invoice_from_partner_list_saves_the_resolved_list(self):
        """فاتورة مسعّرة من قائمة العميل تحمل مرجعها — لا NULL."""
        resp = self._invoice(self.customer)
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(Decimal(str(resp.data["lines"][0]["unit_price"])), Decimal("80.00"))
        invoice = SalesInvoice.objects.get(pk=resp.data["id"])
        self.assertEqual(invoice.price_list_id, self.partner_list.pk)
        self.assertEqual(resp.data["price_list"], self.partner_list.pk)

    def test_invoice_priced_without_any_list_stores_nothing(self):
        """بلا قائمة تسعّر: لا مرجع يُحفظ (سعر الصنف)."""
        resp = self._invoice(self.other_customer)
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(Decimal(str(resp.data["lines"][0]["unit_price"])), Decimal("100.00"))
        invoice = SalesInvoice.objects.get(pk=resp.data["id"])
        self.assertIsNone(invoice.price_list_id)
        self.assertIsNone(resp.data["price_list"])

    def test_list_that_never_touched_a_price_or_discount_is_not_saved(self):
        """قائمة سارية بلا بند للصنف لم تسعّر ولم تخصم: تُترك بلا مرجع."""
        resp = self._invoice(self.other_customer)
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice = SalesInvoice.objects.get(pk=resp.data["id"])
        self.assertNotEqual(invoice.price_list_id, self.empty_list.pk)
        self.assertIsNone(invoice.price_list_id)

    # ------------------------------------------------------------- المرتجع
    def test_return_on_a_priced_invoice_carries_the_same_list(self):
        invoice_resp = self._invoice(self.customer)
        self.assertEqual(invoice_resp.status_code, 201, invoice_resp.content)
        invoice = SalesInvoice.objects.get(pk=invoice_resp.data["id"])

        resp = self._return(
            customer=self.customer,
            unit_price="80",
            invoice=invoice,
            invoice_line=invoice.lines.first(),
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        sales_return = SalesReturn.objects.get(pk=resp.data["id"])
        self.assertEqual(sales_return.price_list_id, self.partner_list.pk)
        self.assertEqual(resp.data["price_list"], self.partner_list.pk)
        self.assertEqual(resp.data["price_list_name"], "قائمة العميل")

    def test_standalone_return_with_a_typed_price_stores_nothing(self):
        """مرتجع بلا فاتورة وسعر مكتوب يدويًا: لا قائمة تُحفظ."""
        resp = self._return(customer=self.customer, unit_price="100")
        self.assertEqual(resp.status_code, 201, resp.content)
        sales_return = SalesReturn.objects.get(pk=resp.data["id"])
        self.assertIsNone(sales_return.price_list_id)
        self.assertIsNone(resp.data["price_list"])

    def test_return_built_from_invoice_line_only_carries_the_list(self):
        """مرتجع يُبنى ببند الفاتورة وحده (بلا `sales_invoice`) يحمل قائمتها.

        الشاشة قد ترسل بند الفاتورة الأصلي وحده، والخدمة تحلّ الفاتورة منه
        عند الترحيل — فكان المرتجع يخرج بلا مرجع قائمة رغم أن سعره من قائمة
        العميل نفسها. المرتجع يحمل قائمة الفاتورة المحلولة كما في المسار
        الصريح.
        """
        invoice_resp = self._invoice(self.customer)
        self.assertEqual(invoice_resp.status_code, 201, invoice_resp.content)
        invoice = SalesInvoice.objects.get(pk=invoice_resp.data["id"])

        resp = self._return(customer=self.customer, unit_price="80", invoice_line=invoice.lines.first())
        self.assertEqual(resp.status_code, 201, resp.content)
        sales_return = SalesReturn.objects.get(pk=resp.data["id"])
        self.assertIsNone(sales_return.sales_invoice_id)
        self.assertEqual(sales_return.price_list_id, self.partner_list.pk)
        self.assertEqual(resp.data["price_list"], self.partner_list.pk)

    def test_return_from_invoice_line_of_unpriced_invoice_stores_nothing(self):
        """بند فاتورة بلا قائمة: المرتجع لا يخترع مرجعًا."""
        invoice_resp = self._invoice(self.other_customer)
        self.assertEqual(invoice_resp.status_code, 201, invoice_resp.content)
        invoice = SalesInvoice.objects.get(pk=invoice_resp.data["id"])
        self.assertIsNone(invoice.price_list_id)

        resp = self._return(customer=self.other_customer, unit_price="100", invoice_line=invoice.lines.first())
        self.assertEqual(resp.status_code, 201, resp.content)
        sales_return = SalesReturn.objects.get(pk=resp.data["id"])
        self.assertIsNone(sales_return.price_list_id)
        self.assertIsNone(resp.data["price_list"])


POS_SESSIONS_URL = "/api/retail/pos-sessions/"


class PosInvoicePriceListReferenceTests(TestCase):
    """نقطة البيع تسعّر من قائمة الأسعار أيضًا — فاتورتها تحمل المرجع نفسه."""

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل نقطة بيع بقائمة", opening_balance=0)
        cls.other_customer = create_customer_with_opening(
            company=cls.company, name="عميل نقطة بيع بلا قائمة", opening_balance=0
        )
        cls.cash = TreasuryAccount.objects.create(
            company=cls.company,
            name="درج الفرع",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(cls.company, "1000"),
            current_balance=Decimal("500"),
            branch=cls.branch,
        )
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف نقطة بيع",
            sku="PL-DOC-POS",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
        )
        Stock.objects.create(company=cls.company, branch=cls.branch, product=cls.product, quantity=Decimal("50"))
        cls.partner_list = PriceList.objects.create(
            company=cls.company, name="قائمة نقطة البيع", kind="SALE", customer=cls.customer
        )
        PriceListLine.objects.create(
            price_list=cls.partner_list, product=cls.product, min_quantity=Decimal("1"), price=Decimal("80")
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

    def _pos_sale(self, customer):
        return pos_sale(
            company=self.company,
            branch=self.branch,
            payment_method="CASH",
            treasury_account=self.cash,
            items=[{"product": self.product, "quantity": Decimal("2")}],
            customer=customer,
            created_by=self.user,
        )

    def test_pos_sale_saves_the_list_that_priced_the_basket(self):
        invoice = self._pos_sale(self.customer)
        self.assertEqual(Decimal(str(invoice.lines.first().unit_price)), Decimal("80.00"))
        self.assertEqual(invoice.price_list_id, self.partner_list.pk)

    def test_pos_sale_without_a_list_stores_nothing(self):
        invoice = self._pos_sale(self.other_customer)
        self.assertEqual(Decimal(str(invoice.lines.first().unit_price)), Decimal("100.00"))
        self.assertIsNone(invoice.price_list_id)
