"""مرتجع بيع لصنف متتبع بتشغيلة: الرصيدان (العام والتشغيلة) معًا.

بند مرتجع بلا تشغيلة كان يُرجع الكمية للرصيد العام وحده، فيزيد المخزون
الفعلي وتبقى أرصدة التشغيلات أقل — فرق دائم يمنع الصرف/البيع المحدد
بالتشغيلة. القاعدة: التشغيلة تُؤخذ من بند المرتجع، وإلا من بند الفاتورة
الأصلية، وإلا يُرفض الترحيل (لا تُخترع تشغيلة).
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account, seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from modules.services import activate_activity, activate_core_modules
from partners.services import create_customer_with_opening
from permissions.services import assign_role, seed_default_roles
from retail.costing import receive_stock
from retail.models import Product, ProductBatch, SalesInvoice, SalesInvoiceLine, SalesReturn, Stock
from retail.services import post_sales_invoice, post_sales_return
from treasury.models import TreasuryAccount, TreasuryTransaction
from treasury.services import post_treasury_transaction


def make_company():
    company = create_company_with_setup(name="شركة مرتجع التشغيلة")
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


class SalesReturnBatchBalanceTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=Decimal("0"))
        self.product = Product.objects.create(
            company=self.company,
            name="صنف تشغيلة",
            sku="RB-1",
            purchase_price=Decimal("400"),
            sale_price=Decimal("1000"),
            cost_method="AVG",
            tax_rate=Decimal("0"),
            tracking_mode=Product.TrackingMode.BATCH,
        )
        self.batch = ProductBatch.objects.create(
            company=self.company,
            branch=self.branch,
            product=self.product,
            batch_number="B1",
            expiry_date=datetime.date.today() + datetime.timedelta(days=90),
            quantity=Decimal("10"),
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("400"),
            created_by=self.user,
        )
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
        )
        post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=Decimal("5000"),
            transaction_date=datetime.date(2026, 1, 2),
            description="تمويل",
            created_by=self.user,
        )
        self.today = datetime.date.today()

    def _stock_qty(self):
        row = Stock.objects.filter(company=self.company, branch=self.branch, product=self.product).first()
        return row.quantity if row is not None else Decimal("0")

    def _sold_invoice(self, quantity="5"):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            invoice_date=self.today,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
        )
        line = SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            batch=self.batch,
            quantity=Decimal(quantity),
            unit_price=Decimal("1000"),
            tax_rate=Decimal("0"),
        )
        post_sales_invoice(invoice, created_by=self.user)
        return invoice, line

    def test_return_without_batch_but_with_invoice_line_infers_batch(self):
        invoice, invoice_line = self._sold_invoice("5")
        self.assertEqual(self._stock_qty(), Decimal("5"))
        self.batch.refresh_from_db()
        self.assertEqual(self.batch.quantity, Decimal("5"))

        ret = SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            sales_invoice=invoice,
            return_date=self.today,
        )
        ret.lines.create(
            product=self.product,
            invoice_line=invoice_line,
            quantity=Decimal("5"),
            unit_price=Decimal("1000"),
            tax_rate=Decimal("0"),
        )
        post_sales_return(ret, created_by=self.user)

        self.assertEqual(self._stock_qty(), Decimal("10"))
        self.batch.refresh_from_db()
        self.assertEqual(self.batch.quantity, Decimal("10"))
        # B02: التشغيلة المستنتجة تُحفظ على سطر المرتجع نفسه لا تبقى NULL.
        self.assertEqual(ret.lines.get().batch_id, self.batch.pk)

    def test_independent_return_without_batch_is_refused(self):
        ret = SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            return_date=self.today,
        )
        ret.lines.create(
            product=self.product,
            quantity=Decimal("2"),
            unit_price=Decimal("1000"),
            tax_rate=Decimal("0"),
        )
        with self.assertRaises(ValueError) as ctx:
            post_sales_return(ret, created_by=self.user)
        self.assertIn("متتبع بالتشغيلة", str(ctx.exception))
        # صفر أثر: الرصيد العام والتشغيلة كما كانا، والمرتجع يبقى مسودة.
        self.assertEqual(self._stock_qty(), Decimal("10"))
        self.batch.refresh_from_db()
        self.assertEqual(self.batch.quantity, Decimal("10"))
        ret.refresh_from_db()
        self.assertEqual(ret.status, SalesReturn.Status.DRAFT)

    def test_return_with_explicit_batch_still_posts(self):
        invoice, invoice_line = self._sold_invoice("5")
        ret = SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            sales_invoice=invoice,
            return_date=self.today,
        )
        ret.lines.create(
            product=self.product,
            invoice_line=invoice_line,
            batch=self.batch,
            quantity=Decimal("5"),
            unit_price=Decimal("1000"),
            tax_rate=Decimal("0"),
        )
        post_sales_return(ret, created_by=self.user)

        self.assertEqual(self._stock_qty(), Decimal("10"))
        self.batch.refresh_from_db()
        self.assertEqual(self.batch.quantity, Decimal("10"))
