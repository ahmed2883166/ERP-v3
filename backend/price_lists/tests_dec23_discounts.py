"""قائمة أسعار كاملة بخصومات وشرائح كمية (٢٣ ديسمبر ٢٠٢٦).

سبب الشغل: شاشة قائمة الأسعار كانت تُرسل `customer` فيرفضه الخادم
(«حقل غير معروف»)، ولم تكن فيها بنود ولا أسعار ولا خصومات. هنا:
- قبول تخصيص العميل/المورّد على رأس القائمة.
- بنود تُحفظ مع القائمة نفسها (لا بعدها فقط) + شرائح كمية لكل بند.
- خصم القائمة (نسبة/مبلغ) وخصم البند (نسبة/مبلغ) وشريحة الكمية.
- حلّ السعر والخصم في فاتورة البيع من القائمة السارية.
- الخصم يقلّل الإيراد وأساس الضريبة، ويُستثنى نصيب القائمة من فحص
  اعتماد الخصم اليدوي (سياسة القائمة لا خصم يدوي).
"""

import datetime
from decimal import Decimal

from rest_framework.test import APIClient
from django.test import TestCase

from approvals.services import sales_invoice_discount
from partners.services import create_customer_with_opening
from price_lists.models import PriceList, PriceListLine, PriceListTier
from price_lists.services import resolve_line_pricing
from retail.models import Product
from retail.tests import invoice_fixtures, make_company


def make_product(company, sku="PL-D1", sale_price="100"):
    return Product.objects.create(
        company=company,
        name=f"صنف {sku}",
        sku=sku,
        purchase_price=Decimal("50"),
        sale_price=Decimal(sale_price),
        tax_rate=Decimal("0"),
    )


class PriceListHeaderAndLinesApiTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.product = make_product(cls.company)
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل القائمة", opening_balance=0)

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _payload(self, **overrides):
        body = {
            "name": "قائمة العميل",
            "kind": "SALE",
            "customer": self.customer.pk,
            "is_active": True,
            "discount_type": "PERCENT",
            "discount_value": "5",
            "lines": [
                {
                    "product": self.product.pk,
                    "price": "90",
                    "min_quantity": "1",
                    "discount_type": "PERCENT",
                    "discount_value": "10",
                    "tiers": [
                        {"min_quantity": "10", "max_quantity": "50", "discount_type": "PERCENT", "discount_value": "5"},
                        {
                            "min_quantity": "50",
                            "max_quantity": None,
                            "discount_type": "PERCENT",
                            "discount_value": "10",
                        },
                    ],
                }
            ],
        }
        body.update(overrides)
        return body

    def test_create_with_customer_and_lines_in_one_request(self):
        """«حقل العميل غير معروف»: العميل يُقبل ويُحفظ على رأس القائمة."""
        resp = self.client.post("/api/price_lists/price-lists/", self._payload(), format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        price_list = PriceList.objects.get(pk=resp.data["id"])
        self.assertEqual(price_list.customer_id, self.customer.pk)
        self.assertEqual(price_list.discount_type, "PERCENT")
        self.assertEqual(price_list.discount_value, Decimal("5"))
        self.assertEqual(resp.data["target_display"], "عميل القائمة")
        self.assertEqual(resp.data["discount_display"], "5%")
        line = price_list.lines.get()
        self.assertEqual(line.price, Decimal("90"))
        self.assertEqual(line.discount_type, "PERCENT")
        self.assertEqual(line.discount_value, Decimal("10"))
        self.assertEqual([tier.min_quantity for tier in line.tiers.all()], [Decimal("10"), Decimal("50")])
        self.assertEqual(resp.data["lines_count"], 1)

    def test_update_replaces_lines_and_tiers(self):
        created = self.client.post("/api/price_lists/price-lists/", self._payload(), format="json")
        price_list = PriceList.objects.get(pk=created.data["id"])
        resp = self.client.put(
            f"/api/price_lists/price-lists/{price_list.pk}/",
            self._payload(
                name="قائمة محدّثة",
                discount_type="AMOUNT",
                discount_value="25",
                lines=[
                    {
                        "product": self.product.pk,
                        "price": "80",
                        "min_quantity": "1",
                        "discount_type": "",
                        "discount_value": "0",
                        "tiers": [],
                    }
                ],
            ),
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        price_list.refresh_from_db()
        self.assertEqual(price_list.name, "قائمة محدّثة")
        self.assertEqual(price_list.discount_type, "AMOUNT")
        line = price_list.lines.get()
        self.assertEqual(line.price, Decimal("80"))
        self.assertEqual(PriceListTier.objects.filter(line=line).count(), 0)

    def test_overlapping_tiers_refused_with_clear_message(self):
        body = self._payload()
        body["lines"][0]["tiers"] = [
            {"min_quantity": "10", "max_quantity": "50", "discount_type": "PERCENT", "discount_value": "5"},
            {"min_quantity": "40", "max_quantity": "100", "discount_type": "PERCENT", "discount_value": "8"},
        ]
        resp = self.client.post("/api/price_lists/price-lists/", body, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("تتداخل", resp.content.decode())
        self.assertFalse(PriceList.objects.filter(name="قائمة العميل").exists())

    def test_open_ended_tier_must_be_last(self):
        body = self._payload()
        body["lines"][0]["tiers"] = [
            {"min_quantity": "10", "max_quantity": None, "discount_type": "PERCENT", "discount_value": "5"},
            {"min_quantity": "50", "max_quantity": "100", "discount_type": "PERCENT", "discount_value": "8"},
        ]
        resp = self.client.post("/api/price_lists/price-lists/", body, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("بلا حد أعلى", resp.content.decode())

    def test_percent_above_hundred_refused(self):
        body = self._payload(discount_type="PERCENT", discount_value="150")
        resp = self.client.post("/api/price_lists/price-lists/", body, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("100", resp.content.decode())

    def test_sale_list_cannot_belong_to_supplier(self):
        from partners.models import Supplier

        supplier = Supplier.objects.create(company=self.company, name="مورّد")
        body = self._payload(customer=None, supplier=supplier.pk)
        resp = self.client.post("/api/price_lists/price-lists/", body, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_general_list_saves_without_partner(self):
        body = self._payload(customer=None)
        resp = self.client.post("/api/price_lists/price-lists/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertIsNone(PriceList.objects.get(pk=resp.data["id"]).customer_id)


class PriceListResolutionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.product = make_product(cls.company, sku="PL-R1")
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل التسعير", opening_balance=0)

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _list(self, name, price, *, customer=None, valid_from=None, is_active=True, **line_kwargs):
        price_list = PriceList.objects.create(
            company=self.company,
            name=name,
            kind=PriceList.Kind.SALE,
            customer=customer,
            valid_from=valid_from,
            is_active=is_active,
        )
        line = PriceListLine.objects.create(
            price_list=price_list, product=self.product, price=Decimal(price), **line_kwargs
        )
        return price_list, line

    def _resolve(self, **params):
        query = {"kind": "SALE", "product": self.product.pk}
        query.update(params)
        return self.client.get("/api/price_lists/price-lists/resolve/", query)

    def test_quantity_tier_discount_returned_for_the_quantity(self):
        _, line = self._list("شرائح", "100", min_quantity=Decimal("1"))
        PriceListTier.objects.create(
            line=line,
            min_quantity=Decimal("10"),
            max_quantity=Decimal("50"),
            discount_type="PERCENT",
            discount_value=Decimal("5"),
        )
        PriceListTier.objects.create(
            line=line, min_quantity=Decimal("50"), discount_type="PERCENT", discount_value=Decimal("10")
        )
        small = self._resolve(price_list=line.price_list_id, quantity="5")
        self.assertEqual(small.status_code, 200, small.content)
        self.assertEqual(small.data["discount_amount"], "0.00")
        self.assertIsNone(small.data["tier"])

        tiered = self._resolve(price_list=line.price_list_id, quantity="10")
        self.assertEqual(tiered.status_code, 200, tiered.content)
        self.assertEqual(tiered.data["price"], "100.00")
        # 10 × 100 = 1000 بخصم 5% = 50
        self.assertEqual(tiered.data["discount_amount"], "50.00")
        self.assertEqual(tiered.data["tier"]["discount_value"], "5.00")

        top = self._resolve(price_list=line.price_list_id, quantity="50")
        self.assertEqual(top.data["discount_amount"], "500.00")  # 50 × 100 = 5000 × 10%

    def test_line_discount_applies_before_the_tier(self):
        _, line = self._list("بند وشريحة", "100", discount_type="PERCENT", discount_value=Decimal("10"))
        PriceListTier.objects.create(
            line=line, min_quantity=Decimal("10"), discount_type="PERCENT", discount_value=Decimal("10")
        )
        resp = self._resolve(price_list=line.price_list_id, quantity="10")
        # 1000 − 10% = 900، ثم شريحة 10% على المتبقي = 90 ⇒ 190
        self.assertEqual(resp.data["line_discount"], "100.00")
        self.assertEqual(resp.data["tier_discount"], "90.00")
        self.assertEqual(resp.data["discount_amount"], "190.00")

    def test_newest_customer_list_wins(self):
        old, _ = self._list("قديمة", "70", customer=self.customer, valid_from=datetime.date(2026, 1, 1))
        new, _ = self._list("أحدث", "80", customer=self.customer, valid_from=datetime.date(2026, 6, 1))
        resp = self._resolve(partner=self.customer.pk, partner_kind="customer")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["price"], "80.00")
        self.assertEqual(resp.data["price_list"], new.pk)

    def test_two_customer_lists_same_start_date_are_a_clear_conflict(self):
        start = datetime.date(2026, 3, 1)
        self._list("أ", "70", customer=self.customer, valid_from=start)
        self._list("ب", "80", customer=self.customer, valid_from=start)
        resp = self._resolve(partner=self.customer.pk, partner_kind="customer")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("قائمتان ساريتان", resp.content.decode())

    def test_inactive_list_is_ignored(self):
        price_list, _ = self._list("موقوفة", "10", is_active=False)
        resp = self._resolve(price_list=price_list.pk)
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertIsNone(resp.data["price"])

    def test_currency_mismatch_is_reported_not_guessed(self):
        from core.models import Currency

        usd, _ = Currency.objects.get_or_create(code="USD", defaults={"name_ar": "دولار أمريكي"})
        price_list = PriceList.objects.create(
            company=self.company, name="بالدولار", kind=PriceList.Kind.SALE, currency=usd
        )
        PriceListLine.objects.create(price_list=price_list, product=self.product, price=Decimal("5"))
        resp = self._resolve(price_list=price_list.pk, currency=self.company.currency_id)
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertIsNone(resp.data["price"])
        self.assertIn("عملة", resp.data["currency_mismatch"])


class InvoiceUsesPriceListDiscountsTests(TestCase):
    """فاتورة البيع: السعر والخصم من القائمة، والخصم يقلّل الإيراد وأساس الضريبة."""

    @classmethod
    def setUpTestData(cls):
        invoice_fixtures(cls)
        cls.price_list = PriceList.objects.create(
            company=cls.company,
            name="قائمة العميل",
            kind=PriceList.Kind.SALE,
            customer=cls.customer,
            discount_type="PERCENT",
            discount_value=Decimal("5"),
        )
        cls.line = PriceListLine.objects.create(
            price_list=cls.price_list,
            product=cls.product,
            price=Decimal("90"),
            discount_type="PERCENT",
            discount_value=Decimal("10"),
        )
        # مستخدم بيع بلا صلاحية اعتماد: خصم يدوي فوق الحد يبقى محكومًا عليه.
        from core.models import User
        from permissions.services import assign_role, seed_default_roles

        roles = seed_default_roles(cls.company)
        cls.sales = User.objects.create_user(
            username="sales-pricelist", password="x", company=cls.company, branch=cls.branch
        )
        assign_role(cls.sales, roles["sales"], cls.company, cls.branch)

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _create_invoice(self, quantity="2", **extra):
        body = {
            "branch": self.branch.pk,
            "customer": self.customer.pk,
            "payment_method": "CREDIT",
            "invoice_date": str(datetime.date.today()),
            "lines": [{"product": self.product.pk, "quantity": quantity}],
        }
        body.update(extra)
        return self.client.post("/api/retail/invoices/", body, format="json")

    def test_price_and_discounts_come_from_the_customer_list(self):
        resp = self._create_invoice()
        self.assertEqual(resp.status_code, 201, resp.content)
        line = resp.data["lines"][0]
        # السعر 90 من قائمة العميل، وخصم البند 10% = 18 على كمية 2
        self.assertEqual(Decimal(str(line["unit_price"])), Decimal("90.00"))
        self.assertEqual(Decimal(str(line["discount_amount"])), Decimal("18.00"))
        self.assertEqual(Decimal(str(line["line_total"])), Decimal("162.00"))
        # خصم القائمة 5% على 162 = 8.10
        self.assertEqual(Decimal(str(resp.data["discount_total"])), Decimal("8.10"))
        self.assertEqual(Decimal(str(resp.data["total"])), Decimal("153.90"))
        # لقطة نصيب القائمة من الخصم: 18 (بند) + 8.10 (قائمة)
        self.assertEqual(Decimal(str(resp.data["price_list_discount_fc"])), Decimal("26.10"))

    def test_quantity_tier_applies_in_the_invoice(self):
        PriceListTier.objects.create(
            line=self.line,
            min_quantity=Decimal("10"),
            max_quantity=Decimal("50"),
            discount_type="PERCENT",
            discount_value=Decimal("5"),
        )
        resp = self._create_invoice(quantity="10")
        self.assertEqual(resp.status_code, 201, resp.content)
        line = resp.data["lines"][0]
        # 10 × 90 = 900 − خصم بند 90 − شريحة 5% على 810 = 40.50 ⇒ 769.50
        self.assertEqual(Decimal(str(line["discount_amount"])), Decimal("130.50"))
        self.assertEqual(Decimal(str(line["line_total"])), Decimal("769.50"))

    def test_explicit_line_price_still_overrides_the_list(self):
        resp = self._create_invoice(lines=[{"product": self.product.pk, "quantity": "1", "price": "120"}])
        self.assertEqual(resp.status_code, 201, resp.content)
        line = resp.data["lines"][0]
        self.assertEqual(Decimal(str(line["unit_price"])), Decimal("120.00"))
        # الخصم من القائمة يبقى على السعر الصريح: 10% من 120
        self.assertEqual(Decimal(str(line["discount_amount"])), Decimal("12.00"))

    def test_list_discount_is_policy_not_a_manual_discount(self):
        """خصم القائمة لا يحتاج اعتماد خصم يدوي — يُستثنى من فحص النسبة."""
        resp = self._create_invoice()
        self.assertEqual(resp.status_code, 201, resp.content)
        from retail.models import SalesInvoice

        invoice = SalesInvoice.objects.get(pk=resp.data["id"])
        pct, amount = sales_invoice_discount(invoice)
        self.assertEqual(pct, Decimal("0"))
        self.assertEqual(amount, Decimal("0.00"))

    def test_manual_discount_above_the_limit_still_needs_approval(self):
        """الخصم اليدوي فوق حد السياسة يبقى محكومًا: نصيب القائمة فقط معفى."""
        self.client.force_authenticate(user=self.sales)
        resp = self._create_invoice(lines=[{"product": self.product.pk, "quantity": "1", "discount_amount": "50"}])
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("retail:approve", resp.content.decode())

    def test_invoice_without_a_list_keeps_the_product_price(self):
        other = make_product(self.company, sku="PL-NOLIST", sale_price="100")
        from retail.models import Stock

        Stock.objects.create(company=self.company, branch=self.branch, product=other, quantity=Decimal("5"))
        resp = self.client.post(
            "/api/retail/invoices/",
            {
                "branch": self.branch.pk,
                "customer": self.customer.pk,
                "payment_method": "CREDIT",
                "invoice_date": str(datetime.date.today()),
                "lines": [{"product": other.pk, "quantity": "1"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        line = resp.data["lines"][0]
        self.assertEqual(Decimal(str(line["unit_price"])), Decimal("100.00"))
        self.assertEqual(Decimal(str(line["discount_amount"])), Decimal("0.00"))
        # خصم القائمة 5% يبقى مطبقًا على إجمالي المستند (سياسة القائمة السارية)
        self.assertEqual(Decimal(str(resp.data["discount_total"])), Decimal("5.00"))


class PriceListPricingUnitTests(TestCase):
    """حساب الخصم على مستوى الخدمة — بلا شبكة ولا مستند."""

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.product = make_product(cls.company, sku="PL-U1")

    def test_amount_discount_is_capped_at_the_line_value(self):
        price_list = PriceList.objects.create(company=self.company, name="مبلغ", kind=PriceList.Kind.SALE)
        line = PriceListLine.objects.create(
            price_list=price_list,
            product=self.product,
            price=Decimal("10"),
            discount_type="AMOUNT",
            discount_value=Decimal("500"),
        )
        pricing = resolve_line_pricing(company=self.company, kind="SALE", product=self.product, price_list=price_list)
        self.assertEqual(pricing.line, line)
        self.assertEqual(pricing.discounts_for(Decimal("30"))[2], Decimal("30.00"))

    def test_no_tier_no_discount(self):
        price_list = PriceList.objects.create(company=self.company, name="عادية", kind=PriceList.Kind.SALE)
        PriceListLine.objects.create(price_list=price_list, product=self.product, price=Decimal("40"))
        pricing = resolve_line_pricing(company=self.company, kind="SALE", product=self.product, price_list=price_list)
        self.assertEqual(pricing.unit_price, Decimal("40"))
        self.assertEqual(pricing.discounts_for(Decimal("80"))[2], Decimal("0.00"))
