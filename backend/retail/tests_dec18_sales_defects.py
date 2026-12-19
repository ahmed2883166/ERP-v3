"""dec18: عيوب المبيعات — حد الائتمان مع المقدمات، التحويل الجزئي، دلالة subtotal، مخزن الصرف.

كل اختبار هنا يفشل قبل الإصلاح ويمر بعده:
- حد الائتمان كان يرفض بيعًا مغطى بالكامل بدفعة مقدمة (المقدمة تُستهلك
  بعد الفحص، فتُحسب تعرضًا وهي ليست كذلك).
- تحويل أمر البيع كان كليًا دائمًا: طلب كمية أقل يُرفض كحقل غير معروف.
- `subtotal` كان صافيًا لخصم البند وإجماليًا لخصم المستند بلا حقل يسمّي
  خصم البند، فيتعذّر على القارئ مطابقة الرقم.
- ترحيل فاتورة البيع كان يصرف من المخزن الافتراضي حتمًا: بيع ٥ من مخزن
  فيه ١٠ مرفوض «المتاح ٣» رغم أن الفرع يملك ١٣.
"""

import datetime
from decimal import Decimal

from django.db.models import Sum
from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import JournalLine
from accounting.services import get_account
from partners.services import create_customer_with_opening
from retail.costing import receive_stock
from retail.models import Product, SalesInvoice, SalesOrder, Stock
from retail.services import create_customer_advance
from retail.tests import make_company
from treasury.models import TreasuryAccount
from warehouses.models import Warehouse


def _product(company, sku="P1"):
    return Product.objects.create(
        company=company,
        name=f"صنف {sku}",
        sku=sku,
        purchase_price=Decimal("50"),
        sale_price=Decimal("100"),
        tax_rate=Decimal("0"),
        cost_method="FIFO",
    )


def _balance(company, code):
    """رصيد حساب بالجنيه (مدين − دائن) من كل القيود المرحّلة."""
    agg = JournalLine.objects.filter(entry__company=company, account__code=code).aggregate(
        debit=Sum("debit"), credit=Sum("credit")
    )
    return ((agg["debit"] or Decimal("0")) - (agg["credit"] or Decimal("0"))).quantize(Decimal("0.01"))


class SalesDefectCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.cash = TreasuryAccount.objects.create(
            company=cls.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(cls.company, "1000"),
        )
        cls.warehouse = Warehouse.objects.create(
            company=cls.company, branch=cls.branch, code="MAIN", name="الرئيسي", is_default=True
        )
        cls.product = _product(cls.company)

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _stock(self, quantity, warehouse=None, unit_cost="50", source_id="seed"):
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal(quantity),
            unit_cost=Decimal(unit_cost),
            source_type="test",
            source_id=source_id,
            warehouse=warehouse if warehouse is not None else self.warehouse,
        )

    def _customer(self, **kw):
        return create_customer_with_opening(company=self.company, name="عميل", **kw)

    def _invoice(self, customer, quantity="10", **extra):
        body = {
            "branch": self.branch.pk,
            "customer": customer.pk,
            "payment_method": "CREDIT",
            "invoice_date": str(datetime.date.today()),
            "lines": [{"product": self.product.pk, "quantity": quantity, "price": "100"}],
        }
        body.update(extra)
        return self.client.post("/api/retail/invoices/", body, format="json")

    def _post_invoice(self, invoice_id, payload=None):
        return self.client.post(f"/api/retail/invoices/{invoice_id}/post/", payload or {}, format="json")


class CreditLimitWithAdvanceTests(SalesDefectCase):
    """بند ١: حد الائتمان يتجاهل الدفعة المقدمة فيرفض بيعًا مغطى."""

    def setUp(self):
        super().setUp()
        self._stock("100")

    def test_advance_covered_invoice_passes_credit_limit(self):
        customer = self._customer(credit_limit=Decimal("500"))
        create_customer_advance(
            company=self.company,
            branch=self.branch,
            customer=customer,
            treasury_account=self.cash,
            amount=Decimal("800"),
            created_by=self.user,
        )
        resp = self._invoice(customer, quantity="10")  # 1,000 آجل، مغطاة 800
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self._post_invoice(resp.data["id"])
        self.assertEqual(resp.status_code, 200, resp.content)
        # المقدمة استُهلكت عند الترحيل: 1100 صافي 200، و2140 صفر.
        self.assertEqual(_balance(self.company, "1100"), Decimal("200.00"))
        self.assertEqual(_balance(self.company, "2140"), Decimal("0.00"))

    def test_advance_partially_covering_still_checks_remaining(self):
        # مقدمة 300 فقط: التعرض 700 > 500 فيبقى الرفض صحيحًا.
        customer = self._customer(credit_limit=Decimal("500"))
        create_customer_advance(
            company=self.company,
            branch=self.branch,
            customer=customer,
            treasury_account=self.cash,
            amount=Decimal("300"),
            created_by=self.user,
        )
        resp = self._invoice(customer, quantity="10")
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self._post_invoice(resp.data["id"])
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("حد الائتمان", str(resp.data))

    def test_without_advance_limit_still_refuses(self):
        customer = self._customer(credit_limit=Decimal("500"))
        resp = self._invoice(customer, quantity="10")
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self._post_invoice(resp.data["id"])
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("حد الائتمان", str(resp.data))


class PartialOrderConversionTests(SalesDefectCase):
    """بند ٢: تحويل أمر البيع جزئيًا — 4 الآن و6 لاحقًا."""

    def setUp(self):
        super().setUp()
        self._stock("100")
        self.customer = self._customer()

    def _order(self, quantity="10", price="100", discount=None):
        body = {
            "branch": self.branch.pk,
            "customer": self.customer.pk,
            "order_date": str(datetime.date.today()),
            "lines": [{"product": self.product.pk, "quantity": quantity, "unit_price": price, "tax_rate": "0"}],
        }
        if discount is not None:
            body["discount_total"] = discount
        resp = self.client.post("/api/retail/orders/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        order_id = resp.data["id"]
        resp = self.client.post(f"/api/retail/orders/{order_id}/confirm/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        order = SalesOrder.objects.get(pk=order_id)
        return order, order.lines.first()

    def _convert(self, order, line_quantity=None):
        payload = {}
        if line_quantity is not None:
            line = order.lines.first()
            payload["lines"] = [{"line": line.pk, "quantity": line_quantity}]
        return self.client.post(f"/api/retail/orders/{order.pk}/convert_to_invoice/", payload, format="json")

    def test_partial_then_remainder(self):
        order, line = self._order()
        resp = self._convert(order, "4")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(Decimal(resp.data["lines"][0]["quantity"]), Decimal("4"))
        self.assertEqual(Decimal(resp.data["total"]), Decimal("400"))
        line.refresh_from_db()
        order.refresh_from_db()
        self.assertEqual(line.invoiced_quantity, Decimal("4"))
        self.assertEqual(order.status, SalesOrder.Status.CONFIRMED)

        resp = self._convert(order, "6")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(Decimal(resp.data["total"]), Decimal("600"))
        line.refresh_from_db()
        order.refresh_from_db()
        self.assertEqual(line.invoiced_quantity, Decimal("10"))
        self.assertEqual(order.status, SalesOrder.Status.INVOICED)

    def test_convert_without_lines_still_takes_everything_remaining(self):
        order, line = self._order()
        self.assertEqual(self._convert(order, "4").status_code, 201)
        resp = self._convert(order)
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(Decimal(resp.data["total"]), Decimal("600"))
        line.refresh_from_db()
        self.assertEqual(line.invoiced_quantity, Decimal("10"))

    def test_quantity_above_remaining_is_refused(self):
        order, _line = self._order()
        self.assertEqual(self._convert(order, "4").status_code, 201)
        resp = self._convert(order, "7")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("المتبقي", str(resp.data))

    def test_zero_quantity_is_refused(self):
        order, _line = self._order()
        resp = self._convert(order, "0")
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_line_from_another_order_is_refused(self):
        order, _line = self._order()
        other, other_line = self._order(quantity="3")
        resp = self.client.post(
            f"/api/retail/orders/{order.pk}/convert_to_invoice/",
            {"lines": [{"line": other_line.pk, "quantity": "1"}]},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_order_discount_is_split_by_invoiced_value(self):
        order, _line = self._order(discount="100")
        first = self._convert(order, "4")
        self.assertEqual(first.status_code, 201, first.content)
        self.assertEqual(Decimal(first.data["discount_total"]), Decimal("40"))
        self.assertEqual(Decimal(first.data["total"]), Decimal("360"))
        second = self._convert(order, "6")
        self.assertEqual(second.status_code, 201, second.content)
        self.assertEqual(Decimal(second.data["discount_total"]), Decimal("60"))
        self.assertEqual(Decimal(second.data["total"]), Decimal("540"))
        total = sum((inv.total for inv in SalesInvoice.objects.filter(sales_order=order)), Decimal("0"))
        self.assertEqual(total, Decimal("900"))


class SubtotalSemanticsTests(SalesDefectCase):
    """بند ٤: دلالة subtotal موحدة، وخصم البند ظاهر في حقل مستقل."""

    def setUp(self):
        super().setUp()
        self._stock("100")
        self.customer = self._customer()

    def _invoice_with(self, line_extra=None, doc_discount=None):
        line = {"product": self.product.pk, "quantity": "10", "price": "100", "tax_rate": "14"}
        line.update(line_extra or {})
        extra = {"discount_total": doc_discount} if doc_discount is not None else {}
        return self._invoice(self.customer, lines=[line], **extra)

    def test_line_discount_is_reported_separately(self):
        resp = self._invoice_with({"discount_amount": "50"})
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(Decimal(resp.data["subtotal"]), Decimal("950"))
        self.assertEqual(Decimal(resp.data["line_discount_total"]), Decimal("50"))
        self.assertEqual(Decimal(resp.data["discount_total"]), Decimal("0"))
        self.assertEqual(Decimal(resp.data["tax_total"]), Decimal("133"))
        self.assertEqual(Decimal(resp.data["total"]), Decimal("1083"))

    def test_document_discount_keeps_subtotal_gross_of_it(self):
        resp = self._invoice_with(doc_discount="100")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(Decimal(resp.data["subtotal"]), Decimal("1000"))
        self.assertEqual(Decimal(resp.data["line_discount_total"]), Decimal("0"))
        self.assertEqual(Decimal(resp.data["discount_total"]), Decimal("100"))
        self.assertEqual(Decimal(resp.data["tax_total"]), Decimal("126"))
        self.assertEqual(Decimal(resp.data["total"]), Decimal("1026"))

    def test_both_discounts_reconcile(self):
        line = {"product": self.product.pk, "quantity": "10", "price": "100", "tax_rate": "14", "discount_amount": "50"}
        resp = self._invoice(self.customer, lines=[line], discount_total="100")
        self.assertEqual(resp.status_code, 201, resp.content)
        subtotal = Decimal(resp.data["subtotal"])
        line_discount = Decimal(resp.data["line_discount_total"])
        doc_discount = Decimal(resp.data["discount_total"])
        tax = Decimal(resp.data["tax_total"])
        total = Decimal(resp.data["total"])
        # الإجمالي قبل كل الخصومات = subtotal + خصم البنود، والنهائي كما هو.
        self.assertEqual(subtotal + line_discount, Decimal("1000"))
        self.assertEqual(subtotal - doc_discount + tax, total)


class PostingWarehouseTests(SalesDefectCase):
    """بند ٧ (جانب البيع): البيع من مخزن غير الافتراضي من الـAPI."""

    def setUp(self):
        super().setUp()
        self.other = Warehouse.objects.create(company=self.company, branch=self.branch, code="B", name="مخزن ب")
        self._stock("3", warehouse=self.warehouse, source_id="main")
        self._stock("10", warehouse=self.other, source_id="other")
        self.customer = self._customer()

    def _stock_of(self, warehouse):
        row = Stock.objects.filter(
            company=self.company, branch=self.branch, product=self.product, warehouse=warehouse
        ).first()
        return row.quantity if row else Decimal("0")

    def test_default_warehouse_post_is_refused_when_it_is_short(self):
        resp = self._invoice(self.customer, quantity="5")
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self._post_invoice(resp.data["id"])
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(self._stock_of(self.warehouse), Decimal("3"))

    def test_post_from_selected_warehouse_succeeds(self):
        resp = self._invoice(self.customer, quantity="5")
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self._post_invoice(resp.data["id"], {"warehouse": self.other.pk})
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(self._stock_of(self.other), Decimal("5"))
        self.assertEqual(self._stock_of(self.warehouse), Decimal("3"))

    def test_warehouse_of_another_company_is_refused(self):
        from core.services import create_company_with_setup

        other_company = create_company_with_setup(name="شركة أخرى للمخزن")
        other_branch = other_company.branches.filter(is_main=True).first()
        foreign = Warehouse.objects.create(company=other_company, branch=other_branch, code="X", name="غريب")
        resp = self._invoice(self.customer, quantity="5")
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self._post_invoice(resp.data["id"], {"warehouse": foreign.pk})
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(self._stock_of(self.other), Decimal("10"))
