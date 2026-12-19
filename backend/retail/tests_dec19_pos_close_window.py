"""إغلاق الوردية يقرأ نافذة الوردية من قاعدة البيانات لا من بايثون.

الاستعلام كان يجيب **كل** دفعات النقد التاريخية للفرع/الخزينة ثم يرمي
معظمها بعد الحساب، فتكلفة الإغلاق تكبر مع عمر البيانات. التقييد يجب أن
يبقى محافظًا على الحالتين:

١) دفعة وقعت داخل الوردية → تُحتسب.
٢) فاتورة مختلطة كُتبت **قبل** الوردية ورُحّلت داخلها → دفعاتها لم يُعَد
   كتابتها، فدفعة أُنشئت قبل الفتح تُحتسب لأن وقت ترحيل فاتورتها داخل
   الوردية. التقييد بوقت الدفعة وحده كان يُسقطها (فرق وهمي +النقدية).
"""

import datetime
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext

from accounting.models import JournalEntry
from accounting.services import get_or_create_account, seed_default_chart
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import activate_activity, activate_core_modules
from partners.services import create_customer_with_opening
from permissions.services import assign_role, seed_default_roles
from retail.costing import receive_stock
from retail.models import PosSession, Product, SalesInvoice, SalesPayment
from retail.services import close_pos_session, post_sales_invoice
from treasury.models import TreasuryAccount, TreasuryTransaction

User = get_user_model()


class PosCloseWindowTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
        seed_default_chart(cls.company)
        activate_core_modules(cls.company)
        activate_activity(cls.company, "retail")
        roles = seed_default_roles(cls.company)
        cls.branch = cls.company.branches.filter(is_main=True).first()
        cls.user = User.objects.create_user(
            username="admin", password="pass1234", role=User.Role.ADMIN, company=cls.company, branch=cls.branch
        )
        assign_role(cls.user, roles["admin"], cls.company, cls.branch)
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل", opening_balance=0)
        cls.cash = TreasuryAccount.objects.create(
            company=cls.company,
            name="درج",
            kind=TreasuryAccount.Kind.CASH,
            account=get_or_create_account(cls.company, "1000"),
            current_balance=Decimal("1000"),
            branch=cls.branch,
        )
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف",
            sku="POS-WIN-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="AVG",
            tax_rate=Decimal("0"),
        )
        receive_stock(
            company=cls.company,
            branch=cls.branch,
            product=cls.product,
            quantity=Decimal("100"),
            unit_cost=Decimal("50"),
            source_type="test",
            source_id="pos-win",
        )
        cls.today = datetime.date.today()

    def _session(self, opening="1000"):
        return PosSession.objects.create(
            company=self.company,
            branch=self.branch,
            treasury_account=self.cash,
            opening_balance=Decimal(opening),
        )

    def _posted_cash_invoice(self, number, amount, created_at):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number=number,
            invoice_date=self.today,
            payment_method=SalesInvoice.PaymentMethod.CASH,
            treasury_account=self.cash,
            status=SalesInvoice.Status.DRAFT,
        )
        invoice.lines.create(
            product=self.product, quantity=Decimal("1"), unit_price=Decimal(amount), tax_rate=Decimal("0")
        )
        payment = SalesPayment.objects.create(
            invoice=invoice,
            treasury_account=self.cash,
            method=SalesPayment.Method.CASH,
            amount=Decimal(amount),
            payment_date=self.today,
        )
        before_txn = TreasuryTransaction.objects.order_by("-pk").values_list("pk", flat=True).first() or 0
        post_sales_invoice(invoice, created_by=self.user)
        # «دفعة قديمة» تعني كل ما كتبه الترحيل في الماضي: وقت الدفعة، وقيد
        # الفاتورة، وحركة الدرج. إرجاع الدفعة وحدها يترك القيد وحركة الخزينة
        # في الوردية الحالية فتُحتسب من مسار آخر (قيود/إيصالات الدرج).
        SalesPayment.objects.filter(pk=payment.pk).update(created_at=created_at)
        invoice.refresh_from_db()
        # كل قيود الفاتورة بأي اصطلاح source_id (رقم الفاتورة أو معرّفها).
        JournalEntry.objects.filter(
            company=self.company,
            source_type="sales_invoice",
            source_id__in=[str(invoice.pk), str(invoice.number)],
        ).update(created_at=created_at)
        TreasuryTransaction.objects.filter(company=self.company, pk__gt=before_txn).update(created_at=created_at)
        return invoice, payment

    def _payments_sql(self):
        with CaptureQueriesContext(connection) as ctx:
            session = self._session()
            close_pos_session(session, counted_cash=Decimal("1000"), closed_by=self.user)
        statements = [q["sql"] for q in ctx.captured_queries if 'FROM "retail_salespayment"' in q["sql"]]
        self.assertTrue(statements, "لم يُقرأ جدول الدفعات أصلًا")
        return statements[0]

    def test_payment_window_is_bounded_in_the_query_not_in_python(self):
        """النافذة في الـWHERE: قراءة كل تاريخ الدرج في كل إغلاق هي العيب."""
        # ٣٠ دفعة قديمة خارج الوردية: كانت كلها تُقرأ في الذاكرة قبل التقييد.
        long_ago = datetime.date.today() - datetime.timedelta(days=400)
        for index in range(30):
            self._posted_cash_invoice(
                f"SI-OLD-{index}",
                "10",
                datetime.datetime.combine(long_ago, datetime.time(10, 0)),
            )
        sql = self._payments_sql()
        self.assertIn('FROM "retail_salespayment"', sql)
        # حدّ أدنى زمني على وقت الدفعة (أو تقييد بفواتير رُحّلت داخل الوردية).
        self.assertTrue(
            "created_at" in sql and ">=" in sql,
            f"الاستعلام بلا حدّ زمني أدنى — يقرأ كل دفعات النقد التاريخية: {sql[:400]}",
        )

    def test_mixed_invoice_drafted_before_shift_still_counts_its_cash(self):
        """الحالة التي كان التقييد بوقت الدفعة وحده يُسقطها."""
        session = self._session()
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number="SI-MIX-WIN",
            invoice_date=self.today,
            payment_method=SalesInvoice.PaymentMethod.CASH,
            treasury_account=self.cash,
            status=SalesInvoice.Status.DRAFT,
        )
        invoice.lines.create(
            product=self.product, quantity=Decimal("4"), unit_price=Decimal("100"), tax_rate=Decimal("0")
        )
        payment = SalesPayment.objects.create(
            invoice=invoice,
            treasury_account=self.cash,
            method=SalesPayment.Method.CASH,
            amount=Decimal("400"),
            payment_date=self.today,
        )
        # الدفعة كُتبت قبل فتح الوردية بساعة، والترحيل داخل الوردية.
        SalesPayment.objects.filter(pk=payment.pk).update(created_at=session.opened_at - datetime.timedelta(hours=1))
        post_sales_invoice(invoice, created_by=self.user)
        close_pos_session(session, counted_cash=Decimal("1400"), closed_by=self.user)
        session.refresh_from_db()
        self.assertEqual(session.expected_cash, Decimal("1400.00"))
        self.assertEqual(session.cash_difference, Decimal("0.00"))
