"""دفعة ١٤ ديسمبر — مخزون: تحويل لا ينقل سيريالًا من فرع ثالث.

القاعدة: سيريال التحويل يجب أن يكون في فرع التحويل المصدر؛ رقم السيريال
وحده لم يكن كافيًا فيُنقل سيريال فرع آخر ويظهر في الوجهة بلا شحنة.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from core.models import Branch
from retail.costing import receive_stock
from retail.models import Product, ProductSerial, SalesInvoice, SalesInvoiceLine, StockTransfer, StockTransferLine
from retail.services import post_stock_transfer
from retail.tests import make_company
from retail.tracking import create_serials


class TransferSerialsSourceBranchTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.branch2 = Branch.objects.create(company=cls.company, name="فرع وجهة", is_main=False)
        cls.branch3 = Branch.objects.create(company=cls.company, name="فرع ثالث", is_main=False)
        cls.today = datetime.date.today()
        cls.product = Product.objects.create(
            company=cls.company,
            name="جهاز",
            sku="SER-1",
            purchase_price=Decimal("100"),
            sale_price=Decimal("150"),
            tracking_mode=Product.TrackingMode.SERIAL,
        )
        for branch, serials in ((cls.branch, ["SRC-1"]), (cls.branch3, ["OTHER-1"])):
            receive_stock(
                company=cls.company,
                branch=branch,
                product=cls.product,
                quantity=Decimal("1"),
                unit_cost=Decimal("100"),
                source_type="test",
                source_id=f"recv-{serials[0]}",
            )
            create_serials(company=cls.company, branch=branch, product=cls.product, serial_numbers=serials)

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.branch2.refresh_from_db()
        self.product.refresh_from_db()

    def _transfer(self, serials):
        transfer = StockTransfer.objects.create(
            company=self.company,
            from_branch=self.branch,
            to_branch=self.branch2,
            number=f"TRF-{'-'.join(serials)}",
            transfer_date=self.today,
        )
        StockTransferLine.objects.create(
            transfer=transfer, product=self.product, quantity=Decimal("1"), serial_numbers=serials
        )
        return transfer

    def test_serial_from_third_branch_refused(self):
        transfer = self._transfer(["OTHER-1"])
        with self.assertRaises(ValueError) as ctx:
            post_stock_transfer(transfer, created_by=self.user)
        self.assertIn("فرع التحويل", str(ctx.exception))
        self.assertEqual(
            ProductSerial.objects.get(serial_number="OTHER-1").branch_id,
            self.branch3.pk,
        )

    def test_serial_from_source_branch_moves(self):
        transfer = self._transfer(["SRC-1"])
        post_stock_transfer(transfer, created_by=self.user)
        self.assertEqual(ProductSerial.objects.get(serial_number="SRC-1").branch_id, self.branch2.pk)


class DocumentDiscountAllocationTests(TestCase):
    """خصم المستند: حصص البنود تتطابق مع الخصم تمامًا فلا تنحرف الضريبة."""

    def _lines(self, totals, rate="15"):
        from types import SimpleNamespace

        return [SimpleNamespace(line_total=Decimal(t), tax_rate=Decimal(rate)) for t in totals]

    def test_shares_sum_to_header_discount(self):
        from retail.services import _allocate_discount

        shares = _allocate_discount([Decimal("20"), Decimal("20")], Decimal("40"), Decimal("0.05"))
        self.assertEqual(sum(shares), Decimal("0.05"))
        self.assertEqual(shares, [Decimal("0.02"), Decimal("0.03")])

    def test_big_line_tax_not_inflated_by_small_line_rounding(self):
        """بندان 18.67 و1.33 بخصم 0.30: الحصة الصحيحة 0.14/0.16 لا 0.14/0.14."""
        from retail.services import compute_doc_totals

        subtotal, discount, tax_total, total = compute_doc_totals(
            self._lines(["18.67", "1.33"]), invoice_discount=Decimal("0.30")
        )
        self.assertEqual(subtotal, Decimal("20.00"))
        self.assertEqual(discount, Decimal("0.30"))
        # الأساس الصحيح: 18.67 − 0.14 = 18.53 ← ضريبة 2.78، و1.33 − 0.16 = 1.17 ← 0.18
        self.assertEqual(tax_total, Decimal("2.96"))
        self.assertEqual(total, Decimal("22.66"))

    def test_no_discount_keeps_per_line_tax_policy(self):
        from retail.services import compute_doc_totals

        _, _, tax_total, _ = compute_doc_totals(self._lines(["0.89", "0.89", "0.89"], rate="14"))
        self.assertEqual(tax_total, Decimal("0.36"))


class BatchLineAdjustmentTests(TestCase):
    """تسوية ببند تشغيلة تُرحَّل فعلًا ولو كان للمنتج أكثر من تشغيلة."""

    @classmethod
    def setUpTestData(cls):
        from core.models import User
        from permissions.services import assign_role, seed_default_roles
        from retail.tracking import receive_batch

        cls.company, cls.branch, cls.user = make_company()
        roles = seed_default_roles(cls.company)
        cls.approver = User.objects.create_user(
            username="approver2", password="x", role=User.Role.ACCOUNTANT, company=cls.company, branch=cls.branch
        )
        assign_role(cls.approver, roles["accountant"], cls.company, cls.branch)
        cls.product = Product.objects.create(
            company=cls.company,
            name="دواء",
            sku="ADJ-BATCH",
            purchase_price=Decimal("10"),
            sale_price=Decimal("20"),
            tracking_mode=Product.TrackingMode.BATCH,
        )
        receive_stock(
            company=cls.company,
            branch=cls.branch,
            product=cls.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("10"),
            source_type="test",
            source_id="adj-a",
        )
        receive_stock(
            company=cls.company,
            branch=cls.branch,
            product=cls.product,
            quantity=Decimal("5"),
            unit_cost=Decimal("10"),
            source_type="test",
            source_id="adj-b",
        )
        cls.batch_a = receive_batch(
            company=cls.company,
            branch=cls.branch,
            product=cls.product,
            batch_number="A",
            expiry_date=None,
            quantity=Decimal("10"),
            unit_cost=Decimal("10"),
        )
        cls.batch_b = receive_batch(
            company=cls.company,
            branch=cls.branch,
            product=cls.product,
            batch_number="B",
            expiry_date=None,
            quantity=Decimal("5"),
            unit_cost=Decimal("10"),
        )

    def setUp(self):
        from rest_framework.test import APIClient

        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.approver.refresh_from_db()

    def test_batch_line_adjustment_posts_with_multiple_batches(self):
        resp = self.client.post(
            "/api/retail/adjustments/",
            {
                "reason_kind": "COUNT",
                "branch": self.branch.pk,
                "adjustment_date": str(datetime.date.today()),
                "lines": [{"product": self.product.pk, "batch": self.batch_a.pk, "counted_quantity": "8"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.client.force_authenticate(user=self.approver)
        resp = self.client.post(f"/api/retail/adjustments/{resp.data['id']}/post/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.batch_a.refresh_from_db()
        self.batch_b.refresh_from_db()
        self.assertEqual(self.batch_a.quantity, Decimal("8"))
        self.assertEqual(self.batch_b.quantity, Decimal("5"))


class InvoiceLineTaxAndDiscountGuardTests(TestCase):
    """ضريبة البند وخصمه: لا تعديل ضريبة بلا اعتماد، ولا خصم أكبر من البند."""

    @classmethod
    def setUpTestData(cls):
        from core.models import User
        from partners.services import create_customer_with_opening
        from permissions.services import assign_role, seed_default_roles
        from retail.models import Stock

        cls.company, cls.branch, cls.admin = make_company()
        roles = seed_default_roles(cls.company)
        cls.sales_user = User.objects.create_user(
            username="sales-dec14", password="x", role=User.Role.SALES, company=cls.company, branch=cls.branch
        )
        assign_role(cls.sales_user, roles["sales"], cls.company, cls.branch)
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل", opening_balance=0)
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف",
            sku="TX-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("114"),
            tax_rate=Decimal("15"),
        )
        Stock.objects.create(company=cls.company, branch=cls.branch, product=cls.product, quantity=Decimal("10"))
        cls.today = str(datetime.date.today())

    def setUp(self):
        from rest_framework.test import APIClient

        self.client = APIClient()

    def _post(self, line, user=None):
        self.client.force_authenticate(user=user or self.sales_user)
        return self.client.post(
            "/api/retail/invoices/",
            {
                "branch": self.branch.pk,
                "customer": self.customer.pk,
                "payment_method": "CREDIT",
                "invoice_date": self.today,
                "lines": [line],
            },
            format="json",
        )

    def test_line_tax_rate_change_needs_approve_permission(self):
        resp = self._post({"product": self.product.pk, "quantity": "1", "price": "114", "tax_rate": "0"})
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("retail:approve", str(resp.content, "utf-8"))

    def test_line_tax_rate_unchanged_passes_without_approve(self):
        resp = self._post({"product": self.product.pk, "quantity": "1", "price": "114", "tax_rate": "15"})
        self.assertEqual(resp.status_code, 201, resp.content)

    def test_line_discount_above_value_refused_when_price_resolved_from_catalog(self):
        """بلا سعر صريح: الخصم 104 على بند قيمته 114 كان يمر ويخرج الفاتورة 10."""
        resp = self._post({"product": self.product.pk, "quantity": "1", "discount_amount": "104"})
        self.assertEqual(resp.status_code, 400, resp.content)


class ReturnOnDraftInvoiceTests(TestCase):
    """مرتجع على فاتورة مسودة غير مرحّلة يُرفض — لا قيد ولا نقد بلا بيع مرحّل."""

    @classmethod
    def setUpTestData(cls):
        from partners.services import create_customer_with_opening
        from retail.models import Stock

        cls.company, cls.branch, cls.user = make_company()
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل", opening_balance=0)
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف",
            sku="DRF-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        Stock.objects.create(company=cls.company, branch=cls.branch, product=cls.product, quantity=Decimal("10"))

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.customer.refresh_from_db()
        self.product.refresh_from_db()

    def test_return_against_draft_invoice_refused(self):
        from retail.models import SalesInvoice, SalesInvoiceLine, SalesReturn, SalesReturnLine
        from retail.services import post_sales_return

        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            invoice_date=datetime.date.today(),
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.DRAFT,
        )
        line = SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("1"),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        ret = SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            sales_invoice=invoice,
            return_date=datetime.date.today(),
        )
        SalesReturnLine.objects.create(
            sales_return=ret,
            product=self.product,
            invoice_line=line,
            quantity=Decimal("1"),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        with self.assertRaises(ValueError) as ctx:
            post_sales_return(ret, created_by=self.user)
        self.assertIn("غير مرحّلة", str(ctx.exception))
        ret.refresh_from_db()
        self.assertEqual(ret.status, SalesReturn.Status.DRAFT)


class PosSessionReceiptsTests(TestCase):
    """مطابقة الوردية: إيصال قبض نقدي على الدرج يدخل في المتوقع."""

    @classmethod
    def setUpTestData(cls):
        from accounting.services import get_account
        from partners.services import create_customer_with_opening
        from retail.models import PosSession, Stock
        from treasury.models import TreasuryAccount

        cls.company, cls.branch, cls.user = make_company()
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل", opening_balance=0)
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف",
            sku="POS-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        Stock.objects.create(company=cls.company, branch=cls.branch, product=cls.product, quantity=Decimal("10"))
        cls.cash = TreasuryAccount.objects.create(
            company=cls.company,
            branch=cls.branch,
            name="درج الكاشير",
            kind="CASH",
            account=get_account(cls.company, "1000"),
            opening_balance=Decimal("0"),
            current_balance=Decimal("0"),
        )
        cls.session = PosSession.objects.create(
            company=cls.company,
            branch=cls.branch,
            treasury_account=cls.cash,
            opening_balance=Decimal("0"),
        )

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.cash.refresh_from_db()
        self.customer.refresh_from_db()
        self.product.refresh_from_db()
        self.session.refresh_from_db()

    def test_cash_receipt_during_shift_counted_in_expected_cash(self):
        from accounting.services import get_account
        from retail.services import close_pos_session, post_sales_invoice
        from treasury.services import post_treasury_transaction

        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            invoice_date=datetime.date.today(),
            payment_method=SalesInvoice.PaymentMethod.CASH,
            treasury_account=self.cash,
            status=SalesInvoice.Status.APPROVED,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("5"),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        post_sales_invoice(invoice, created_by=self.user)

        # إيصال قبض نقدي على نفس الدرج داخل الوردية (100).
        post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind="RECEIPT",
            amount=Decimal("100"),
            transaction_date=datetime.date.today(),
            description="تحصيل نقدي على الدرج",
            counterpart_account=get_account(self.company, "1100"),
            created_by=self.user,
        )

        closed = close_pos_session(self.session, counted_cash=Decimal("600"), closed_by=self.user)
        self.assertEqual(closed.expected_cash, Decimal("600.00"))
        self.assertEqual(closed.cash_difference, Decimal("0.00"))


class OpeningStockTrackingTests(TestCase):
    """الرصيد الافتتاحي لمنتج متتبع ينشئ تشغيلته/سيريالاته."""

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.product = Product.objects.create(
            company=cls.company,
            name="جهاز",
            sku="OPEN-SER",
            purchase_price=Decimal("100"),
            sale_price=Decimal("150"),
            tracking_mode=Product.TrackingMode.SERIAL,
        )

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.product.refresh_from_db()

    def test_serial_opening_creates_serials(self):
        from retail.models import ProductSerial
        from retail.services import create_opening_stock

        create_opening_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("2"),
            unit_cost=Decimal("100"),
            opening_date=datetime.date.today(),
            serial_numbers=["OP-1", "OP-2"],
            created_by=self.user,
        )
        self.assertEqual(
            ProductSerial.objects.filter(product=self.product, status=ProductSerial.Status.AVAILABLE).count(), 2
        )

    def test_tracked_opening_without_tracking_data_refused(self):
        from retail.services import create_opening_stock

        with self.assertRaises(ValueError) as ctx:
            create_opening_stock(
                company=self.company,
                branch=self.branch,
                product=self.product,
                quantity=Decimal("2"),
                unit_cost=Decimal("100"),
                opening_date=datetime.date.today(),
                created_by=self.user,
            )
        self.assertIn("سيريال", str(ctx.exception))

    def test_batch_opening_creates_batch(self):
        from retail.models import ProductBatch
        from retail.services import create_opening_stock

        product = Product.objects.create(
            company=self.company,
            name="دواء",
            sku="OPEN-BAT",
            purchase_price=Decimal("10"),
            sale_price=Decimal("20"),
            tracking_mode=Product.TrackingMode.BATCH,
        )
        create_opening_stock(
            company=self.company,
            branch=self.branch,
            product=product,
            quantity=Decimal("5"),
            unit_cost=Decimal("10"),
            opening_date=datetime.date.today(),
            batch_number="OPEN-B1",
            created_by=self.user,
        )
        batch = ProductBatch.objects.get(product=product, batch_number="OPEN-B1")
        self.assertEqual(batch.quantity, Decimal("5"))


class LineDiscountLimitSettingTests(TestCase):
    """حد خصم بند البيع إعداد على الشركة لا رقم محفور في الكود."""

    @classmethod
    def setUpTestData(cls):
        from accounting.services import accounting_settings
        from core.models import User
        from partners.services import create_customer_with_opening
        from permissions.services import assign_role, seed_default_roles
        from retail.models import Stock

        cls.company, cls.branch, cls.admin = make_company()
        roles = seed_default_roles(cls.company)
        cls.sales_user = User.objects.create_user(
            username="sales-limit", password="x", role=User.Role.SALES, company=cls.company, branch=cls.branch
        )
        assign_role(cls.sales_user, roles["sales"], cls.company, cls.branch)
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل", opening_balance=0)
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف",
            sku="LIM-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        Stock.objects.create(company=cls.company, branch=cls.branch, product=cls.product, quantity=Decimal("50"))
        cls.settings = accounting_settings(cls.company)
        cls.today = str(datetime.date.today())

    def setUp(self):
        from rest_framework.test import APIClient

        self.client = APIClient()
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.sales_user.refresh_from_db()

    def _post(self, discount):
        self.client.force_authenticate(user=self.sales_user)
        return self.client.post(
            "/api/retail/invoices/",
            {
                "branch": self.branch.pk,
                "customer": self.customer.pk,
                "payment_method": "CREDIT",
                "invoice_date": self.today,
                "lines": [{"product": self.product.pk, "quantity": "10", "price": "100", "discount_amount": discount}],
            },
            format="json",
        )

    def test_default_limit_is_ten_percent(self):
        self.assertEqual(self.settings.max_line_discount_pct, Decimal("10.00"))
        self.assertEqual(self._post("100").status_code, 201)  # 10% من 1000
        self.assertEqual(self._post("100.01").status_code, 400)

    def test_company_limit_is_used(self):
        self.settings.max_line_discount_pct = Decimal("25")
        self.settings.save(update_fields=["max_line_discount_pct", "updated_at"])
        self.assertEqual(self._post("250").status_code, 201)  # 25% مسموح بالإعداد الجديد
        self.assertEqual(self._post("251").status_code, 400)

    def test_zero_limit_needs_approval_for_any_line_discount(self):
        self.settings.max_line_discount_pct = Decimal("0")
        self.settings.save(update_fields=["max_line_discount_pct", "updated_at"])
        resp = self._post("1")
        self.assertEqual(resp.status_code, 400, resp.content)
