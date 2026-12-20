"""تكلفة المرتجع من تكلفة البيع التاريخية — لا من التكلفة الحالية.

بند ١ (مراجعة المخزون ٢٠ ديسمبر): مرتجع سطر بيع قديم بلا تكلفة محفوظة
كان يُكلَّف بـ``current_unit_cost`` (متوسط/آخر طبقة الآن)، فيعكس من
تكلفة البضاعة المباعة مبلغًا يخالف التكلفة الأصلية. القرار: التكلفة
تُقرأ من حركة الصرف المسجّلة للمستند، وإلا من طبقة FIFO قائمة، وإلا
يُرفض المرتجع برسالة صريحة.

وبند ٤: مجموع قيمة طبقات الاستلام يساوي قيمة الاستلام بالقرش حتى
للكميات الأقل من وحدة واحدة.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from partners.services import create_customer_with_opening
from retail.costing import receive_stock
from retail.models import (
    Product,
    SalesInvoice,
    SalesInvoiceLine,
    SalesReturn,
    SalesReturnLine,
    StockCostLayer,
    StockMovement,
)
from retail.services import post_sales_invoice, post_sales_return
from retail.tests import make_company
from warehouses.models import Warehouse


class ReturnHistoricalCostTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.warehouse = Warehouse.objects.create(
            company=self.company, branch=self.branch, code="RH1", name="مخزن", is_default=True
        )
        self.customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=0)
        self.product = Product.objects.create(
            company=self.company,
            name="منتج تاريخي",
            sku="RH-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
            tax_rate=Decimal("0"),
        )

    def _posted_invoice(self, quantity=Decimal("10"), cost=Decimal("10")):
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("100"),
            unit_cost=cost,
            source_type="test",
            source_id="seed-rh-1",
            warehouse=self.warehouse,
        )
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number="INV-RH",
            invoice_date=datetime.date.today(),
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=quantity,
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        return post_sales_invoice(invoice, created_by=self.user)

    def _strip_line_cost(self, invoice):
        """يحاكي فاتورة قديمة رُحّلت قبل تسجيل تكلفة البند وتفصيل الطبقات."""
        line = invoice.lines.get()
        line.unit_cost = Decimal("0")
        line.cogs_amount = Decimal("0")
        line.layer_breakdown = []
        line.save(update_fields=["unit_cost", "cogs_amount", "layer_breakdown"])
        return line

    def _return(self, invoice, quantity, number="SR-RH1"):
        ret = SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            sales_invoice=invoice,
            number=number,
            return_date=datetime.date.today(),
        )
        line = SalesReturnLine.objects.create(
            sales_return=ret,
            invoice_line=invoice.lines.get(),
            product=self.product,
            quantity=quantity,
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        return ret, line

    def test_return_uses_historical_sale_cost_not_current_cost(self):
        invoice = self._posted_invoice(cost=Decimal("10"))
        self._strip_line_cost(invoice)
        # استلام لاحق أغلى يرفع التكلفة الحالية إلى ٥٠ — لا يجوز أن تسرّب للمرتجع.
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("100"),
            unit_cost=Decimal("50"),
            source_type="test",
            source_id="seed-rh-2",
            warehouse=self.warehouse,
        )
        ret, _line = self._return(invoice, Decimal("5"))
        posted = post_sales_return(ret, created_by=self.user)
        return_line = posted.lines.get()
        self.assertEqual(return_line.unit_cost, Decimal("10"))
        self.assertEqual(return_line.cogs_amount, Decimal("50"))

    def test_return_refused_when_no_historical_cost_available(self):
        invoice = self._posted_invoice(cost=Decimal("10"))
        self._strip_line_cost(invoice)
        # لا حركة بيع مسجّلة ولا طبقة قائمة: لا تكلفة تاريخية تُقرأ.
        StockMovement.objects.filter(
            company=self.company, source_type="sales_invoice", source_id=invoice.number
        ).delete()
        StockCostLayer.objects.filter(company=self.company, product=self.product).delete()
        ret, _line = self._return(invoice, Decimal("1"))
        with self.assertRaises(ValueError) as caught:
            post_sales_return(ret, created_by=self.user)
        self.assertIn("التكلفة الأصلية", str(caught.exception))


class ReceiptLayerRoundingTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.warehouse = Warehouse.objects.create(
            company=self.company, branch=self.branch, code="RR1", name="مخزن", is_default=True
        )
        self.product = Product.objects.create(
            company=self.company,
            name="منتج تقريب",
            sku="RR-1",
            purchase_price=Decimal("0"),
            sale_price=Decimal("1"),
            cost_method="FIFO",
            tax_rate=Decimal("0"),
        )

    def _layer_value(self):
        return sum(
            (layer.quantity * layer.unit_cost for layer in StockCostLayer.objects.filter(product=self.product)),
            Decimal("0"),
        )

    def test_single_unit_layer_equals_receipt_value(self):
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("1"),
            unit_cost=Decimal("0.005"),
            source_type="test",
            source_id="seed-rr-1",
            warehouse=self.warehouse,
        )
        self.assertEqual(self._layer_value(), Decimal("0.01"))

    def test_fractional_unit_layer_equals_receipt_value(self):
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("0.5"),
            unit_cost=Decimal("0.01"),
            source_type="test",
            source_id="seed-rr-2",
            warehouse=self.warehouse,
        )
        self.assertEqual(self._layer_value(), Decimal("0.01"))


class StockCostInitializationTests(TestCase):
    """البندان ٢ و٣: تهيئة المتوسط/الطبقات من الحركات التاريخية."""

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.warehouse = Warehouse.objects.create(
            company=self.company, branch=self.branch, code="RI1", name="مخزن", is_default=True
        )

    def _legacy_stock(self, product, quantity):
        """رصيد أُدخل قبل نظام الطبقات: كمية بلا طبقات ومتوسط غير مهيأ."""
        from retail.models import Stock

        return Stock.objects.create(
            company=self.company,
            branch=self.branch,
            warehouse=self.warehouse,
            product=product,
            quantity=quantity,
            average_cost=Decimal("0"),
            average_cost_initialized=False,
        )

    def _movement(self, product, quantity, unit_cost, kind="PURCHASE_RECEIPT"):
        StockMovement.objects.create(
            company=self.company,
            branch=self.branch,
            warehouse=self.warehouse,
            product=product,
            kind=kind,
            quantity=quantity,
            unit_cost=unit_cost,
        )

    def test_fifo_layers_built_from_receipt_history(self):
        from retail.cost_initialization import initialize_stock_costs

        product = Product.objects.create(
            company=self.company,
            name="قديم FIFO",
            sku="RI-1",
            purchase_price=Decimal("999"),
            sale_price=Decimal("1"),
            cost_method="FIFO",
            tax_rate=Decimal("0"),
        )
        self._legacy_stock(product, Decimal("10"))
        self._movement(product, Decimal("10"), Decimal("25"))
        summary = initialize_stock_costs(company=self.company)
        self.assertEqual(summary["layers"], 1)
        layers = StockCostLayer.objects.filter(product=product, quantity__gt=0)
        self.assertEqual(sum(layer.quantity for layer in layers), Decimal("10"))
        self.assertEqual(sum(layer.quantity * layer.unit_cost for layer in layers), Decimal("250"))
        # الصرف بعد التهيئة بتكلفة تاريخية لا بسعر الشراء.
        from retail.costing import consume_stock

        cost = consume_stock(
            company=self.company,
            branch=self.branch,
            product=product,
            quantity=Decimal("2"),
            warehouse=self.warehouse,
        )
        self.assertEqual(cost, Decimal("50"))

    def test_average_built_from_receipt_history(self):
        from retail.cost_initialization import initialize_stock_costs

        product = Product.objects.create(
            company=self.company,
            name="قديم AVG",
            sku="RI-2",
            purchase_price=Decimal("999"),
            sale_price=Decimal("1"),
            cost_method="AVG",
            tax_rate=Decimal("0"),
        )
        stock = self._legacy_stock(product, Decimal("10"))
        self._movement(product, Decimal("5"), Decimal("10"))
        self._movement(product, Decimal("5"), Decimal("20"))
        summary = initialize_stock_costs(company=self.company)
        self.assertEqual(summary["averages"], 1)
        stock.refresh_from_db()
        self.assertTrue(stock.average_cost_initialized)
        self.assertEqual(stock.average_cost, Decimal("15"))

    def test_unresolved_stock_marks_product_cost_estimated(self):
        from retail.cost_initialization import initialize_stock_costs

        product = Product.objects.create(
            company=self.company,
            name="بلا تاريخ",
            sku="RI-3",
            purchase_price=Decimal("7"),
            sale_price=Decimal("1"),
            cost_method="FIFO",
            tax_rate=Decimal("0"),
        )
        self._legacy_stock(product, Decimal("3"))
        summary = initialize_stock_costs(company=self.company)
        self.assertEqual(summary["unresolved"], 1)
        product.refresh_from_db()
        self.assertTrue(product.cost_estimated)

    def test_partial_coverage_marks_cost_estimated(self):
        from retail.cost_initialization import initialize_stock_costs

        product = Product.objects.create(
            company=self.company,
            name="تغطية جزئية",
            sku="RI-4",
            purchase_price=Decimal("7"),
            sale_price=Decimal("1"),
            cost_method="FIFO",
            tax_rate=Decimal("0"),
        )
        self._legacy_stock(product, Decimal("10"))
        self._movement(product, Decimal("4"), Decimal("20"))
        initialize_stock_costs(company=self.company)
        product.refresh_from_db()
        self.assertTrue(product.cost_estimated)
        layers = StockCostLayer.objects.filter(product=product, quantity__gt=0)
        self.assertEqual(sum(layer.quantity for layer in layers), Decimal("10"))


class PosUnknownProductTests(TestCase):
    """البند ٦: معرف صنف غير موجود في نقطة البيع ⇒ ٤٠٠ برسالة عربية."""

    @classmethod
    def setUpTestData(cls):
        from accounting.services import get_account
        from core.models import User
        from permissions.services import assign_role, seed_default_roles
        from retail.models import PosSession
        from treasury.models import TreasuryAccount

        cls.company, cls.branch, cls.admin = make_company()
        roles = seed_default_roles(cls.company)
        cls.sales = User.objects.create_user(
            username="pos-unknown", password="x", role=User.Role.SALES, company=cls.company, branch=cls.branch
        )
        assign_role(cls.sales, roles["sales"], cls.company, cls.branch)
        cls.cash = TreasuryAccount.objects.create(
            company=cls.company,
            branch=cls.branch,
            name="صندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(cls.company, "1000"),
        )
        PosSession.objects.create(company=cls.company, branch=cls.branch, treasury_account=cls.cash)

    def test_unknown_product_returns_arabic_400(self):
        from rest_framework.test import APIClient

        client = APIClient()
        client.force_authenticate(user=self.sales)
        resp = client.post(
            "/api/retail/pos-sale/",
            {
                "branch": self.branch.pk,
                "payment_method": "CASH",
                "treasury_account": self.cash.pk,
                "items": [{"product": 999999, "quantity": "1"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("999999", str(resp.data))

    def test_service_rejects_unknown_product_with_arabic_message(self):
        """مسار الخدمة المباشر (بلا مسلسل): رسالة عربية لا DoesNotExist خام."""
        from retail.services import pos_sale

        with self.assertRaises(ValueError) as caught:
            pos_sale(
                company=self.company,
                branch=self.branch,
                payment_method="CASH",
                treasury_account=self.cash,
                items=[{"product": 999999, "quantity": "1"}],
                created_by=self.sales,
            )
        self.assertIn("999999", str(caught.exception))
        self.assertIn("غير موجود", str(caught.exception))


class PosSerializerMessageTests(TestCase):
    """البند ١ (v4): رسالة صنف غير موجود عربية على الـAPI."""

    @classmethod
    def setUpTestData(cls):
        from accounting.services import get_account
        from core.models import User
        from permissions.services import assign_role, seed_default_roles
        from retail.models import PosSession
        from treasury.models import TreasuryAccount

        cls.company, cls.branch, cls.admin = make_company()
        roles = seed_default_roles(cls.company)
        cls.sales = User.objects.create_user(
            username="pos-msg", password="x", role=User.Role.SALES, company=cls.company, branch=cls.branch
        )
        assign_role(cls.sales, roles["sales"], cls.company, cls.branch)
        cls.cash = TreasuryAccount.objects.create(
            company=cls.company,
            branch=cls.branch,
            name="صندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(cls.company, "1000"),
        )
        PosSession.objects.create(company=cls.company, branch=cls.branch, treasury_account=cls.cash)

    def test_api_message_is_arabic_and_names_the_id(self):
        from rest_framework.test import APIClient

        client = APIClient()
        client.force_authenticate(user=self.sales)
        resp = client.post(
            "/api/retail/pos-sale/",
            {
                "branch": self.branch.pk,
                "payment_method": "CASH",
                "treasury_account": self.cash.pk,
                "items": [{"product": 999999, "quantity": "1"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("الصنف بالمعرف", str(resp.data))
        self.assertIn("999999", str(resp.data))

    def test_negative_price_override_is_refused(self):
        from rest_framework.test import APIClient

        product = Product.objects.create(
            company=self.company,
            name="صنف",
            sku="POS-NEG",
            purchase_price=Decimal("5"),
            sale_price=Decimal("10"),
            tax_rate=Decimal("0"),
        )
        from retail.models import Stock

        Stock.objects.create(company=self.company, branch=self.branch, product=product, quantity=Decimal("5"))
        client = APIClient()
        client.force_authenticate(user=self.admin)
        resp = client.post(
            "/api/retail/pos-sale/",
            {
                "branch": self.branch.pk,
                "payment_method": "CASH",
                "treasury_account": self.cash.pk,
                "items": [{"product": product.pk, "quantity": "1"}],
                "price_overrides": [{"product": product.pk, "unit_price": "-5"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)


class CountVarianceValueTests(TestCase):
    """البند ٢ (v4): قيمة فرق الجرد المعروضة = قيمة القيد الفعلية."""

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.warehouse = Warehouse.objects.create(
            company=self.company, branch=self.branch, code="CV1", name="مخزن", is_default=True
        )
        self.product = Product.objects.create(
            company=self.company,
            name="صنف بطبقتين",
            sku="CV-1",
            purchase_price=Decimal("10"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
            tax_rate=Decimal("0"),
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("10"),
            source_type="test",
            source_id="cv-old",
            warehouse=self.warehouse,
            movement_date=datetime.date(2026, 1, 1),
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("20"),
            source_type="test",
            source_id="cv-new",
            warehouse=self.warehouse,
            movement_date=datetime.date(2026, 2, 1),
        )

    def _session(self):
        from retail.models import StockCountLine, StockCountSession

        session = StockCountSession.objects.create(
            company=self.company,
            branch=self.branch,
            number="SC-CV",
            count_date=datetime.date.today(),
            status=StockCountSession.Status.REVIEW,
            # منشئ مختلف عن المعتمد: منع الاعتماد الذاتي حارس قائم.
            created_by=None,
        )
        StockCountLine.objects.create(
            session=session,
            product=self.product,
            system_quantity=Decimal("20"),
            counted_quantity=Decimal("15"),
        )
        return session

    def test_variance_value_matches_posted_journal(self):
        from retail.services import approve_count_session, count_session_variances

        session = self._session()
        rows = count_session_variances(session)
        self.assertEqual(rows[0]["difference_value"], "-50.00")
        approved = approve_count_session(session, created_by=self.user)
        entry = approved.adjustment.journal_entry
        debit_5200 = sum((line.debit for line in entry.lines.all() if line.account.code == "5200"), Decimal("0"))
        self.assertEqual(debit_5200, Decimal("50.00"))


class StandaloneReturnCostTests(TestCase):
    """البند الأخير (v5): مرتجع بلا سطر فاتورة بلا تكلفة ⇒ رفض عربي."""

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.warehouse = Warehouse.objects.create(
            company=self.company, branch=self.branch, code="SA1", name="مخزن", is_default=True
        )
        self.customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=0)
        self.product = Product.objects.create(
            company=self.company,
            name="صنف مرتجع مستقل",
            sku="SA-1",
            purchase_price=Decimal("30"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
            tax_rate=Decimal("0"),
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("10"),
            source_type="test",
            source_id="sa-seed",
            warehouse=self.warehouse,
        )

    def _return(self, unit_cost=Decimal("0")):
        ret = SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number="SR-SA1",
            return_date=datetime.date.today(),
        )
        SalesReturnLine.objects.create(
            sales_return=ret,
            product=self.product,
            quantity=Decimal("2"),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
            unit_cost=unit_cost,
        )
        return ret

    def test_standalone_return_without_cost_is_refused(self):
        with self.assertRaises(ValueError) as caught:
            post_sales_return(self._return(), created_by=self.user)
        self.assertIn("تكلفة الوحدة", str(caught.exception))

    def test_standalone_return_with_explicit_cost_posts(self):
        posted = post_sales_return(self._return(unit_cost=Decimal("10")), created_by=self.user)
        self.assertEqual(posted.lines.get().cogs_amount, Decimal("20"))


class InvoiceReversalCostTests(TestCase):
    """عكس فاتورة بلا تاريخ تكلفة: مرفوض برسالة حل، أو بتكلفة صريحة."""

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.warehouse = Warehouse.objects.create(
            company=self.company, branch=self.branch, code="RV1", name="مخزن", is_default=True
        )
        self.customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=0)
        self.product = Product.objects.create(
            company=self.company,
            name="صنف عكس",
            sku="RV-1",
            purchase_price=Decimal("40"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
            tax_rate=Decimal("0"),
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("10"),
            source_type="test",
            source_id="rv-seed",
            warehouse=self.warehouse,
        )
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number="INV-RV",
            invoice_date=datetime.date.today(),
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("2"),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        self.invoice = post_sales_invoice(invoice, created_by=self.user)
        # يمحو أي تاريخ تكلفة: لا حركة صرف للمستند ولا طبقة قائمة.
        StockMovement.objects.filter(
            company=self.company, source_type="sales_invoice", source_id=self.invoice.number
        ).delete()
        StockCostLayer.objects.filter(company=self.company, product=self.product).delete()
        line = self.invoice.lines.get()
        line.unit_cost = Decimal("0")
        line.cogs_amount = Decimal("0")
        line.layer_breakdown = []
        line.save(update_fields=["unit_cost", "cogs_amount", "layer_breakdown"])

    def test_reversal_without_cost_is_refused_with_solution(self):
        from retail.services import reverse_sales_invoice

        with self.assertRaises(ValueError) as caught:
            reverse_sales_invoice(self.invoice, created_by=self.user, reason="إلغاء")
        message = str(caught.exception)
        self.assertIn("حدّد تكلفة الوحدة", message)
        self.assertIn("init_stock_costs", message)

    def test_reversal_with_explicit_cost_passes(self):
        from retail.services import reverse_sales_invoice

        reversed_invoice = reverse_sales_invoice(
            self.invoice, created_by=self.user, reason="إلغاء", unit_cost_override=Decimal("40")
        )
        self.assertEqual(reversed_invoice.status, SalesInvoice.Status.REVERSED)
        movement = StockMovement.objects.filter(
            company=self.company,
            source_type="sales_invoice_reverse",
            source_id=self.invoice.number,
            product=self.product,
        ).first()
        self.assertIsNotNone(movement)
        self.assertEqual(movement.unit_cost, Decimal("40.0000"))
