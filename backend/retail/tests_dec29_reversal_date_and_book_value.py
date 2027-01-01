"""عكس المرتجع: كل حركة بتاريخ العكس، وقيمة المخزون ترجع زي ما كانت.

العيب (مراجعة أحمد): `reverse_sales_return` تستقبل `entry_date` لعكس القيد
لكن حركة المخزون وفروق التكلفة تُسجَّل بتاريخ `sales_return.return_date`،
فتظهر حركة العكس في يناير وقيده في فبراير، وتتغير تقارير يناير بعد العكس.

الحارس الثاني: عكس مرتجع بطبقات FIFO يجب أن يعيد `Stock.book_value` والطبقات
إلى ما كانت عليه بالقرش، فلا يظهر فرق بين قيمة المخزون والأستاذ.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account, seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from modules.services import activate_activity, activate_core_modules
from partners.services import create_customer_with_opening
from permissions.services import assign_role, seed_default_roles
from retail.costing import receive_stock
from retail.models import Product, SalesInvoice, SalesReturn, Stock, StockCostLayer, StockMovement
from retail.services import post_sales_return, reverse_sales_return
from treasury.models import TreasuryAccount, TreasuryTransaction
from treasury.services import post_treasury_transaction


def make_company():
    company = create_company_with_setup(name="شركة عكس المرتجع")
    # عبور رأس السنة: فتح فترات السنة السابقة والقادمة (إعداد اختبارات فقط).
    from core.test_support import open_rollover_periods

    open_rollover_periods(company)
    seed_default_chart(company)
    activate_core_modules(company)
    activate_activity(company, "retail")
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    user = User.objects.create_user(
        username="admin", password="pass1234", role=User.Role.ADMIN, company=company, branch=branch
    )
    assign_role(user, roles["admin"], company, branch)
    return company, branch, user


class ReversalDateTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل", opening_balance=Decimal("0"))
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف",
            sku="REV-DATE-1",
            purchase_price=Decimal("400"),
            sale_price=Decimal("1000"),
            tax_rate=Decimal("0"),
            cost_method="FIFO",
        )
        receive_stock(
            company=cls.company,
            branch=cls.branch,
            product=cls.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("400"),
            created_by=cls.user,
            movement_date=datetime.date(2025, 12, 1),
        )
        cash = TreasuryAccount.objects.create(
            company=cls.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(cls.company, "1000"),
        )
        post_treasury_transaction(
            company=cls.company,
            treasury_account=cash,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=Decimal("5000"),
            # تاريخ اليوم: سنة مالية مفتوحة دائمًا في بيئة التست، وتمويل الدرج
            # لا علاقة له بتاريخ حركة المخزون المختبَرة.
            transaction_date=datetime.date.today(),
            description="تمويل",
            created_by=cls.user,
        )

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _invoice(self, invoice_date):
        resp = self.client.post(
            "/api/retail/invoices/",
            {
                "branch": self.branch.pk,
                "customer": self.customer.pk,
                "invoice_date": str(invoice_date),
                "payment_method": "CREDIT",
                "lines": [{"product": self.product.pk, "quantity": "2", "unit_price": "1000", "tax_rate": "0"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self.client.post(f"/api/retail/invoices/{resp.data['id']}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        return SalesInvoice.objects.get(pk=resp.data["id"])

    def test_reversal_moves_stock_and_cost_on_the_reversal_date(self):
        """مرتجع ١٠ يناير يُعكس في ٢٠ فبراير: القيد وحركة المخزون في فبراير."""
        return_date = datetime.date(2026, 1, 10)
        reversal_date = datetime.date(2026, 2, 20)
        invoice = self._invoice(return_date)
        sales_return = SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            sales_invoice=invoice,
            return_date=return_date,
        )
        sales_return.lines.create(
            product=self.product,
            invoice_line=invoice.lines.first(),
            quantity=Decimal("1"),
            unit_price=Decimal("1000"),
            tax_rate=Decimal("0"),
        )
        post_sales_return(sales_return, created_by=self.user)
        sales_return.refresh_from_db()
        original_entry = sales_return.journal_entry
        january_movements = StockMovement.objects.filter(
            company=self.company, movement_date__lte=datetime.date(2026, 1, 31)
        ).count()

        from accounting.models import JournalEntry

        reverse_sales_return(sales_return, created_by=self.user, reason="خطأ", entry_date=reversal_date)
        sales_return.refresh_from_db()

        # قيد العكس مربوط بالأصل عبر reversal_of (المرتجع لا يحمل حقل قيد عكس).
        reversal_entry = JournalEntry.objects.get(reversal_of=original_entry)
        self.assertEqual(reversal_entry.entry_date, reversal_date, "قيد العكس بتاريخ المرتجع الأصلي")
        original_entry.refresh_from_db()
        self.assertEqual(original_entry.status, JournalEntry.Status.REVERSED)
        reversal_movements = StockMovement.objects.filter(company=self.company, source_type="sales_return_reverse")
        self.assertTrue(reversal_movements.exists(), "لا حركة مخزون للعكس")
        self.assertEqual(
            {row.movement_date for row in reversal_movements},
            {reversal_date},
            "حركة المخزون بتاريخ غير تاريخ العكس",
        )
        # تقرير يناير ما اتغيّرش: لا حركة جديدة بتاريخ داخل يناير.
        self.assertEqual(
            StockMovement.objects.filter(company=self.company, movement_date__lte=datetime.date(2026, 1, 31)).count(),
            january_movements,
        )


class BookValueRestoredTests(TestCase):
    """عكس مرتجع FIFO يعيد قيمة المخزون والطبقات كما كانت بالقرش."""

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل ب", opening_balance=Decimal("0"))
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف طبقتين",
            sku="REV-BV-1",
            purchase_price=Decimal("100"),
            sale_price=Decimal("300"),
            tax_rate=Decimal("0"),
            cost_method="FIFO",
        )
        receive_stock(
            company=cls.company,
            branch=cls.branch,
            product=cls.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("100"),
            created_by=cls.user,
            movement_date=datetime.date(2026, 1, 1),
        )
        receive_stock(
            company=cls.company,
            branch=cls.branch,
            product=cls.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("150"),
            created_by=cls.user,
            movement_date=datetime.date(2026, 1, 2),
        )
        cash = TreasuryAccount.objects.create(
            company=cls.company,
            name="الصندوق ب",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(cls.company, "1000"),
        )
        post_treasury_transaction(
            company=cls.company,
            treasury_account=cash,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=Decimal("5000"),
            transaction_date=datetime.date(2026, 1, 1),
            description="تمويل",
            created_by=cls.user,
        )

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _snapshot(self):
        stock = Stock.objects.get(company=self.company, branch=self.branch, product=self.product)
        layers = [
            (layer.quantity, layer.unit_cost)
            for layer in StockCostLayer.objects.filter(
                company=self.company, branch=self.branch, product=self.product
            ).order_by("pk")
        ]
        return stock.quantity, stock.book_value, layers

    def test_reversing_a_fifo_return_restores_the_book_value(self):
        invoice_date = datetime.date(2026, 1, 5)
        resp = self.client.post(
            "/api/retail/invoices/",
            {
                "branch": self.branch.pk,
                "customer": self.customer.pk,
                "invoice_date": str(invoice_date),
                "payment_method": "CREDIT",
                "lines": [{"product": self.product.pk, "quantity": "15", "unit_price": "300", "tax_rate": "0"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self.client.post(f"/api/retail/invoices/{resp.data['id']}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        invoice = SalesInvoice.objects.get(pk=resp.data["id"])

        before_return = self._snapshot()
        sales_return = SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            sales_invoice=invoice,
            return_date=datetime.date(2026, 1, 10),
        )
        sales_return.lines.create(
            product=self.product,
            invoice_line=invoice.lines.first(),
            quantity=Decimal("15"),
            unit_price=Decimal("300"),
            tax_rate=Decimal("0"),
        )
        post_sales_return(sales_return, created_by=self.user)
        sales_return.refresh_from_db()
        after_return = self._snapshot()
        self.assertGreater(after_return[1], before_return[1], "المرتجع لم يزد قيمة المخزون")

        reverse_sales_return(
            sales_return,
            created_by=self.user,
            reason="عكس",
            entry_date=datetime.date(2026, 2, 20),
        )
        after_reversal = self._snapshot()
        self.assertEqual(
            after_reversal[1],
            before_return[1],
            "قيمة المخزون الدفترية لم ترجع لحالتها قبل المرتجع",
        )
        self.assertEqual(after_reversal[0], before_return[0], "كمية المخزون لم ترجع")
        self.assertEqual(after_reversal[2], before_return[2], "طبقات التكلفة لم ترجع كما كانت")
