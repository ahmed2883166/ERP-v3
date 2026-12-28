"""استبدال منتج (بند هـ٣): مرتجع + بديل، والفرق وحده يُحصَّل أو يُرد.

المرجع الحسابي لكل اختبار:
  فاتورة أصلية: صنف أ × 2 بسعر 20 (تكلفته 10) = 40.
  استبدال: ردّ أ × 1 (20) واستلام ب × 2 بسعر 25 (تكلفته 15) = 50.
  الفرق = 50 − 20 = 30 يُحصَّل من العميل، وذمة العميل بعد المستند
  تساوي الفاتورة الأصلية 40 وحدها.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account
from partners.services import create_customer_with_opening
from retail.costing import receive_stock, stock_value
from retail.models import (
    CustomerReceipt,
    Product,
    ProductExchange,
    ProductExchangeLine,
    SalesInvoice,
    SalesInvoiceLine,
    SalesReturn,
    Stock,
)
from retail.services import (
    customer_outstanding,
    post_product_exchange,
    post_sales_invoice,
    reverse_product_exchange,
)
from retail.tests import make_company
from treasury.models import TreasuryAccount
from warehouses.models import Warehouse


class ProductExchangeTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.warehouse = Warehouse.objects.create(
            company=self.company, branch=self.branch, code="EXW", name="مخزن الاستبدال", is_default=True
        )
        self.customer = create_customer_with_opening(company=self.company, name="عميل استبدال", opening_balance=0)
        self.returned_product = Product.objects.create(
            company=self.company,
            name="صنف مُرتجع",
            sku="EX-A",
            purchase_price=Decimal("10"),
            sale_price=Decimal("20"),
            cost_method="FIFO",
            tax_rate=Decimal("0"),
        )
        self.replacement_product = Product.objects.create(
            company=self.company,
            name="صنف بديل",
            sku="EX-B",
            purchase_price=Decimal("15"),
            sale_price=Decimal("25"),
            cost_method="FIFO",
            tax_rate=Decimal("0"),
        )
        for product, cost in ((self.returned_product, "10"), (self.replacement_product, "15")):
            receive_stock(
                company=self.company,
                branch=self.branch,
                product=product,
                quantity=Decimal("10"),
                unit_cost=Decimal(cost),
                source_type="test",
                source_id=f"seed-{product.sku}",
                warehouse=self.warehouse,
            )
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number="INV-EX-1",
            invoice_date=datetime.date.today(),
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.returned_product,
            quantity=Decimal("2"),
            unit_price=Decimal("20"),
            tax_rate=Decimal("0"),
        )
        self.invoice = post_sales_invoice(invoice, created_by=self.user)
        self.invoice_line = self.invoice.lines.get()

    # ————— أدوات —————
    def _stock(self, product):
        row = Stock.objects.get(company=self.company, branch=self.branch, product=product)
        return row.quantity

    def _exchange(self, *, returned_qty="1", replacement_qty="2", treasury=None, replacement_price="25"):
        exchange = ProductExchange.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            sales_invoice=self.invoice,
            exchange_date=datetime.date.today(),
            treasury_account=treasury,
        )
        ProductExchangeLine.objects.create(
            exchange=exchange,
            side=ProductExchangeLine.Side.RETURNED,
            product=self.returned_product,
            invoice_line=self.invoice_line,
            quantity=Decimal(returned_qty),
            unit_price=Decimal("20"),
            tax_rate=Decimal("0"),
        )
        ProductExchangeLine.objects.create(
            exchange=exchange,
            side=ProductExchangeLine.Side.REPLACEMENT,
            product=self.replacement_product,
            quantity=Decimal(replacement_qty),
            unit_price=Decimal(replacement_price),
            tax_rate=Decimal("0"),
        )
        return exchange

    def _balanced(self, entry):
        debit = sum((line.debit for line in entry.lines.all()), Decimal("0"))
        credit = sum((line.credit for line in entry.lines.all()), Decimal("0"))
        self.assertEqual(debit, credit)

    # ————— الترحيل —————
    def test_posts_return_and_replacement_and_books_only_the_difference(self):
        exchange = post_product_exchange(self._exchange(), created_by=self.user)

        self.assertEqual(exchange.status, ProductExchange.Status.POSTED)
        self.assertTrue(exchange.number.startswith("EX-"))
        # المرتجع والبديل مستندان حقيقيان مربوطان بالمستند.
        self.assertEqual(exchange.sales_return.status, SalesReturn.Status.POSTED)
        self.assertEqual(exchange.replacement_invoice.status, SalesInvoice.Status.POSTED)
        self.assertEqual(exchange.returned_total, Decimal("20.00"))
        self.assertEqual(exchange.replacement_total, Decimal("50.00"))
        self.assertEqual(exchange.difference, Decimal("30.00"))
        # المخزون: المرتجع عاد بطبقة تكلفته (10)، والبديل خرج بطبقتها (15×2).
        self.assertEqual(self._stock(self.returned_product), Decimal("9"))
        self.assertEqual(self._stock(self.replacement_product), Decimal("8"))
        # ذمة العميل = الفاتورة الأصلية + الفرق وحده: المرتجع خفّض 20
        # والبديل زاد 50، فلا يبقى من المستند إلا 30 زيادة على الفاتورة.
        self.assertEqual(customer_outstanding(self.company, self.customer), Decimal("70.00"))
        self.assertIsNone(exchange.receipt_id)

    def test_each_entry_is_balanced(self):
        exchange = post_product_exchange(self._exchange(), created_by=self.user)
        for entry in (
            self.invoice.journal_entry,
            exchange.sales_return.journal_entry,
            exchange.replacement_invoice.journal_entry,
        ):
            self._balanced(entry)

    def test_no_double_posting_of_the_same_document(self):
        exchange = post_product_exchange(self._exchange(), created_by=self.user)
        # الترحيل الثاني للمستند مرفوض — لا ترحيل مزدوج.
        with self.assertRaises(ValueError):
            post_product_exchange(exchange, created_by=self.user)
        self.assertEqual(SalesReturn.objects.filter(sales_invoice=self.invoice).count(), 1)
        self.assertEqual(SalesInvoice.objects.filter(customer=self.customer).count(), 2)

    # ————— ربط الحساب —————
    def test_collecting_the_difference_creates_a_real_receipt(self):
        """تحصيل الفرق نقدًا = سند قبض حقيقي على الخزينة، لا قيد يدوي على 1100."""
        cash = TreasuryAccount.objects.create(
            company=self.company,
            name="صندوق الاستبدال",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            branch=self.branch,
            current_balance=Decimal("500"),
        )
        exchange = post_product_exchange(self._exchange(treasury=cash), created_by=self.user)
        self.assertEqual(exchange.difference, Decimal("30.00"))
        self.assertIsNotNone(exchange.receipt_id)
        receipt = exchange.receipt
        self.assertEqual(receipt.status, CustomerReceipt.Status.POSTED)
        self.assertEqual(receipt.amount, Decimal("30.00"))
        # النقد دخل الخزينة، والذمة عادت إلى الفاتورة الأصلية وحدها.
        cash.refresh_from_db()
        self.assertEqual(cash.current_balance, Decimal("530.00"))
        self.assertEqual(customer_outstanding(self.company, self.customer), Decimal("40.00"))
        self._balanced(receipt.treasury_transaction.journal_entry)

    def test_cash_refund_of_a_negative_difference_is_refused(self):
        cash = TreasuryAccount.objects.create(
            company=self.company,
            name="صندوق ٢",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            branch=self.branch,
            current_balance=Decimal("500"),
        )
        exchange = ProductExchange.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            sales_invoice=self.invoice,
            exchange_date=datetime.date.today(),
            treasury_account=cash,
        )
        ProductExchangeLine.objects.create(
            exchange=exchange,
            side=ProductExchangeLine.Side.RETURNED,
            product=self.returned_product,
            invoice_line=self.invoice_line,
            quantity=Decimal("1"),
            unit_price=Decimal("20"),
            tax_rate=Decimal("0"),
        )
        ProductExchangeLine.objects.create(
            exchange=exchange,
            side=ProductExchangeLine.Side.REPLACEMENT,
            product=self.replacement_product,
            quantity=Decimal("1"),
            unit_price=Decimal("10"),
            tax_rate=Decimal("0"),
        )
        with self.assertRaisesMessage(ValueError, "الفرق لصالح العميل"):
            post_product_exchange(exchange, created_by=self.user)

    def test_zero_difference_needs_no_receipt(self):
        exchange = post_product_exchange(
            self._exchange(returned_qty="1", replacement_qty="1", replacement_price="20"),
            created_by=self.user,
        )
        self.assertEqual(exchange.difference, Decimal("0.00"))
        self.assertIsNone(exchange.receipt_id)
        self.assertEqual(customer_outstanding(self.company, self.customer), Decimal("40.00"))

    def test_customer_keeps_only_the_original_invoice_when_difference_is_refunded(self):
        """ردّ فرق للعميل: البضاعة الأرخص بدلًا من الأغلى (الفرق سالب)."""
        exchange = ProductExchange.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            sales_invoice=self.invoice,
            exchange_date=datetime.date.today(),
        )
        ProductExchangeLine.objects.create(
            exchange=exchange,
            side=ProductExchangeLine.Side.RETURNED,
            product=self.returned_product,
            invoice_line=self.invoice_line,
            quantity=Decimal("2"),
            unit_price=Decimal("20"),
            tax_rate=Decimal("0"),
        )
        ProductExchangeLine.objects.create(
            exchange=exchange,
            side=ProductExchangeLine.Side.REPLACEMENT,
            product=self.replacement_product,
            quantity=Decimal("1"),
            unit_price=Decimal("15"),
            tax_rate=Decimal("0"),
        )
        post_product_exchange(exchange, created_by=self.user)
        # البديل أرخص: الفرق رصيد دائن للعميل على حسابه، ويُرد بمستند
        # استرداد — لا نقد يخرج من المستند نفسه.
        self.assertEqual(exchange.difference, Decimal("-25.00"))
        self.assertIsNone(exchange.receipt_id)
        self.assertEqual(customer_outstanding(self.company, self.customer), Decimal("15.00"))

    # ————— الحمايات —————
    def test_return_quantity_cannot_exceed_sold(self):
        exchange = self._exchange(returned_qty="3")
        with self.assertRaisesMessage(ValueError, "تتجاوز"):
            post_product_exchange(exchange, created_by=self.user)

    def test_original_invoice_must_be_posted(self):
        draft = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            invoice_date=datetime.date.today(),
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
        )
        exchange = self._exchange()
        exchange.sales_invoice = draft
        exchange.save(update_fields=["sales_invoice"])
        with self.assertRaisesMessage(ValueError, "غير مرحّلة"):
            post_product_exchange(exchange, created_by=self.user)

    def test_exchange_needs_a_replacement_side(self):
        exchange = ProductExchange.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            sales_invoice=self.invoice,
            exchange_date=datetime.date.today(),
        )
        ProductExchangeLine.objects.create(
            exchange=exchange,
            side=ProductExchangeLine.Side.RETURNED,
            product=self.returned_product,
            invoice_line=self.invoice_line,
            quantity=Decimal("1"),
            unit_price=Decimal("20"),
            tax_rate=Decimal("0"),
        )
        with self.assertRaisesMessage(ValueError, "بلا صنف بديل"):
            post_product_exchange(exchange, created_by=self.user)

    # ————— العكس —————
    def test_reverse_restores_stock_entries_and_customer_balance(self):
        exchange = post_product_exchange(self._exchange(), created_by=self.user)
        self.assertEqual(stock_value(self.company, self.branch, self.returned_product), Decimal("90.00"))
        reverse_product_exchange(exchange, created_by=self.user)

        exchange.refresh_from_db()
        self.assertEqual(exchange.status, ProductExchange.Status.REVERSED)
        self.assertEqual(exchange.sales_return.status, SalesReturn.Status.REVERSED)
        self.assertEqual(exchange.replacement_invoice.status, SalesInvoice.Status.REVERSED)
        # كل شيء عاد كما كان بعد الفاتورة الأصلية.
        self.assertEqual(self._stock(self.returned_product), Decimal("8"))
        self.assertEqual(self._stock(self.replacement_product), Decimal("10"))
        self.assertEqual(customer_outstanding(self.company, self.customer), Decimal("40.00"))
        self.assertEqual(stock_value(self.company, self.branch, self.returned_product), Decimal("80.00"))

    def test_reverse_is_refused_twice(self):
        exchange = post_product_exchange(self._exchange(), created_by=self.user)
        reverse_product_exchange(exchange, created_by=self.user)
        with self.assertRaisesMessage(ValueError, "غير مرحّل"):
            reverse_product_exchange(exchange, created_by=self.user)


class ProductExchangeApiTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.warehouse = Warehouse.objects.create(
            company=self.company, branch=self.branch, code="EXW2", name="مخزن", is_default=True
        )
        self.customer = create_customer_with_opening(company=self.company, name="عميل API", opening_balance=0)
        self.old = Product.objects.create(
            company=self.company,
            name="قديم",
            sku="API-A",
            purchase_price=Decimal("10"),
            sale_price=Decimal("20"),
            cost_method="FIFO",
            tax_rate=Decimal("0"),
        )
        self.new = Product.objects.create(
            company=self.company,
            name="جديد",
            sku="API-B",
            purchase_price=Decimal("15"),
            sale_price=Decimal("25"),
            cost_method="FIFO",
            tax_rate=Decimal("0"),
        )
        for product, cost in ((self.old, "10"), (self.new, "15")):
            receive_stock(
                company=self.company,
                branch=self.branch,
                product=product,
                quantity=Decimal("5"),
                unit_cost=Decimal(cost),
                source_type="test",
                source_id=f"api-{product.sku}",
                warehouse=self.warehouse,
            )
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number="INV-API-1",
            invoice_date=datetime.date.today(),
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice, product=self.old, quantity=Decimal("1"), unit_price=Decimal("20"), tax_rate=Decimal("0")
        )
        self.invoice = post_sales_invoice(invoice, created_by=self.user)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def test_create_post_and_report(self):
        payload = {
            "sales_invoice": self.invoice.pk,
            "exchange_date": datetime.date.today().isoformat(),
            "lines": [
                {
                    "side": "RETURNED",
                    "product": self.old.pk,
                    "invoice_line": self.invoice.lines.get().pk,
                    "quantity": "1",
                    "unit_price": "20",
                    "tax_rate": "0",
                },
                {
                    "side": "REPLACEMENT",
                    "product": self.new.pk,
                    "quantity": "2",
                    "unit_price": "25",
                    "tax_rate": "0",
                },
            ],
        }
        created = self.client.post("/api/retail/exchanges/", payload, format="json")
        self.assertEqual(created.status_code, 201, created.content)
        exchange_id = created.json()["id"]
        self.assertEqual(Decimal(created.json()["difference"]), Decimal("30.00"))

        posted = self.client.post(f"/api/retail/exchanges/{exchange_id}/post/", {}, format="json")
        self.assertEqual(posted.status_code, 200, posted.content)
        self.assertEqual(posted.json()["status"], "POSTED")

        report = self.client.get("/api/retail/exchanges/report/")
        self.assertEqual(report.status_code, 200, report.content)
        rows = report.json()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["customer_name"], "عميل API")
        self.assertIn("قديم", rows[0]["returned_items"])
        self.assertIn("جديد", rows[0]["replacement_items"])
        self.assertEqual(Decimal(rows[0]["difference"]), Decimal("30.00"))

        reversed_resp = self.client.post(f"/api/retail/exchanges/{exchange_id}/reverse/", {}, format="json")
        self.assertEqual(reversed_resp.status_code, 200, reversed_resp.content)
        self.assertEqual(reversed_resp.json()["status"], "REVERSED")

    def test_api_refuses_returning_a_product_not_on_the_invoice(self):
        """ردّ صنف لم يُبع على هذه الفاتورة مرفوض قبل أي حفظ."""
        payload = {
            "sales_invoice": self.invoice.pk,
            "lines": [
                {"side": "RETURNED", "product": self.new.pk, "quantity": "1", "unit_price": "25"},
                {"side": "REPLACEMENT", "product": self.new.pk, "quantity": "1", "unit_price": "25"},
            ],
        }
        response = self.client.post("/api/retail/exchanges/", payload, format="json")
        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn("ليس في الفاتورة الأصلية", str(response.json()))
