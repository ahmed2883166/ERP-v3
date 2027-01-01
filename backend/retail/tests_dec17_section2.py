"""تقرير ١٦ ديسمبر — القسم ٢، البندان ٦ و٩.

٦) تغيير التكلفة المعيارية (أو طريقة الشركة الافتراضية) مع مخزون قائم
   كان يمرّ بلا حارس فيعيد تقييم الرصيد بلا قيد مقابل في 1200.
٩) مطابقة وردية POS كانت تفقد حركات الدرج الفعلية: تقيس الفواتير والمرتجعات
   بوقت الإنشاء لا بوقت الترحيل/القبض، ولا تطرح نقدًا خرج من الدرج.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from core.models import User
from core.serializers import CompanySerializer
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import activate_activity, activate_core_modules
from permissions.services import assign_role, seed_default_roles
from retail.costing import receive_stock
from retail.models import PosSession, Product, SalesInvoice, SalesPayment, Stock, StockCostLayer
from retail.serializers import ProductSerializer
from retail.services import close_pos_session
from accounting.services import get_or_create_account, seed_default_chart
from treasury.models import TreasuryAccount, TreasuryTransaction


def make_company():
    company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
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


class StandardCostGuardTests(TestCase):
    """بند ٢/٦ — شق التكلفة المعيارية."""

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف معياري",
            sku="STD-1",
            purchase_price=Decimal("100"),
            sale_price=Decimal("150"),
            standard_cost=Decimal("100"),
            cost_method="STD",
            tax_rate=Decimal("0"),
        )
        receive_stock(
            company=cls.company,
            branch=cls.branch,
            product=cls.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("100"),
            source_type="test",
            source_id="std-1",
        )

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.product.refresh_from_db()

    def _patch(self, **payload):
        return ProductSerializer(self.product, data=payload, partial=True)

    def test_standard_cost_change_refused_with_stock_on_hand(self):
        serializer = self._patch(standard_cost="10")
        self.assertFalse(serializer.is_valid())
        self.assertIn("standard_cost", serializer.errors)
        self.product.refresh_from_db()
        self.assertEqual(self.product.standard_cost, Decimal("100"))

    def test_purchase_price_change_refused_when_it_is_the_cost(self):
        # التكلفة المعيارية صفر = سعر الشراء هو التكلفة الفعلية.
        self.product.standard_cost = Decimal("0")
        self.product.save(update_fields=["standard_cost"])
        serializer = self._patch(purchase_price="10")
        self.assertFalse(serializer.is_valid())
        self.assertIn("purchase_price", serializer.errors)

    def test_change_allowed_on_non_standard_method(self):
        # FIFO لا يقرأ التكلفة المعيارية، فلا مبرر للحظر.
        self.product.cost_method = "FIFO"
        self.product.save(update_fields=["cost_method"])
        serializer = self._patch(standard_cost="10")
        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_change_allowed_without_stock(self):
        Stock.objects.filter(product=self.product).update(quantity=Decimal("0"))
        StockCostLayer.objects.filter(product=self.product).update(quantity=Decimal("0"))
        serializer = self._patch(standard_cost="10")
        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_company_default_change_refused_with_inherited_stock(self):
        product = Product.objects.create(
            company=self.company,
            name="صنف وارث",
            sku="INH-1",
            purchase_price=Decimal("100"),
            sale_price=Decimal("150"),
            cost_method=None,
            tax_rate=Decimal("0"),
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=product,
            quantity=Decimal("10"),
            unit_cost=Decimal("100"),
            source_type="test",
            source_id="inh-1",
        )
        serializer = CompanySerializer(self.company, data={"default_cost_method": "STD"}, partial=True)
        self.assertFalse(serializer.is_valid())
        self.assertIn("default_cost_method", serializer.errors)

    def test_company_default_change_allowed_without_stock(self):
        serializer = CompanySerializer(self.company, data={"default_cost_method": "AVG"}, partial=True)
        self.assertTrue(serializer.is_valid(), serializer.errors)


class PosShiftDrawerReconciliationTests(TestCase):
    """بند ٢/٩ — سيناريو التقرير حرفيًا.

    درج افتتاحي 1,000، فاتورة نقدية 500 أُنشئت قبل الوردية ورُحّلت وقُبضت
    خلالها، وصُرف من الدرج 300 خلال الوردية: الفعلي 1,200، والمتوقع 1,200
    لا 1,000.
    """

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.cash = TreasuryAccount.objects.create(
            company=cls.company,
            name="درج الكاشير",
            kind=TreasuryAccount.Kind.CASH,
            account=get_or_create_account(cls.company, "1000"),
            current_balance=Decimal("0"),
        )
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف",
            sku="POS-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="AVG",
            tax_rate=Decimal("0"),
        )
        receive_stock(
            company=cls.company,
            branch=cls.branch,
            product=cls.product,
            quantity=Decimal("50"),
            unit_cost=Decimal("50"),
            source_type="test",
            source_id="pos-1",
        )
        cls.today = datetime.date.today()

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.cash.refresh_from_db()
        self.product.refresh_from_db()

    def test_invoice_created_before_shift_counts_when_paid_inside(self):
        # فاتورة مسودة أُنشئت "قبل الوردية".
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            number="SI-POS-1",
            invoice_date=self.today,
            payment_method=SalesInvoice.PaymentMethod.CASH,
            status=SalesInvoice.Status.DRAFT,
        )
        invoice.lines.create(
            product=self.product,
            quantity=Decimal("5"),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        session = PosSession.objects.create(
            company=self.company,
            branch=self.branch,
            treasury_account=self.cash,
            opening_balance=Decimal("1000"),
        )
        # تُرحَّل وتُقبض خلال الوردية: الدفعة تُنشأ الآن (بعد فتح الوردية).
        invoice.status = SalesInvoice.Status.POSTED
        invoice.save(update_fields=["status"])
        SalesPayment.objects.create(
            invoice=invoice,
            treasury_account=self.cash,
            method=SalesPayment.Method.CASH,
            amount=Decimal("500"),
            payment_date=self.today,
        )
        # صرف 300 من الدرج خلال الوردية.
        TreasuryTransaction.objects.create(
            company=self.company,
            treasury_account=self.cash,
            kind=TreasuryTransaction.Kind.PAYMENT,
            amount=Decimal("300"),
            transaction_date=self.today,
            counterpart_account=get_or_create_account(self.company, "5200"),
        )

        close_pos_session(session, counted_cash=Decimal("1200"), closed_by=self.user)
        session.refresh_from_db()
        self.assertEqual(session.expected_cash, Decimal("1200.00"))
        self.assertEqual(session.cash_difference, Decimal("0.00"))

    def test_payment_of_other_drawer_is_not_counted(self):
        other = TreasuryAccount.objects.create(
            company=self.company,
            name="درج آخر",
            kind=TreasuryAccount.Kind.CASH,
            account=get_or_create_account(self.company, "1000"),
            current_balance=Decimal("0"),
        )
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            number="SI-POS-2",
            invoice_date=self.today,
            payment_method=SalesInvoice.PaymentMethod.CASH,
            status=SalesInvoice.Status.POSTED,
        )
        invoice.lines.create(
            product=self.product, quantity=Decimal("1"), unit_price=Decimal("100"), tax_rate=Decimal("0")
        )
        session = PosSession.objects.create(
            company=self.company,
            branch=self.branch,
            treasury_account=self.cash,
            opening_balance=Decimal("1000"),
        )
        SalesPayment.objects.create(
            invoice=invoice,
            treasury_account=other,
            method=SalesPayment.Method.CASH,
            amount=Decimal("100"),
            payment_date=self.today,
        )
        close_pos_session(session, counted_cash=Decimal("1000"), closed_by=self.user)
        session.refresh_from_db()
        self.assertEqual(session.expected_cash, Decimal("1000.00"))


class QuotationAcceptanceLockTests(TestCase):
    """القسم ٢ — المحتملة الثانية: قبول عرض السعر بلا قفل صف.

    قبولان متزامنان كانا يمران معًا فيأخذ العرض رقمين من العدّاد ويُقبل
    مرتين؛ القفل يجعل الثاني يرى ACCEPTED فيُرفض.
    """

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.today = datetime.date.today()
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف",
            sku="QUO-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.product.refresh_from_db()

    def _quotation(self, valid_until=None):
        from retail.models import SalesQuotation

        quotation = SalesQuotation.objects.create(
            company=self.company,
            branch=self.branch,
            number="",
            quotation_date=self.today,
            valid_until=valid_until,
            status=SalesQuotation.Status.DRAFT,
        )
        quotation.lines.create(product=self.product, quantity=Decimal("2"), unit_price=Decimal("100"))
        return quotation

    def test_second_acceptance_is_refused(self):
        from retail.services import accept_quotation

        quotation = self._quotation()
        accept_quotation(quotation, branch=self.branch)
        quotation.refresh_from_db()
        self.assertEqual(quotation.status, "ACCEPTED")
        with self.assertRaises(ValueError):
            accept_quotation(quotation, branch=self.branch)

    def test_expired_quotation_is_saved_as_expired(self):
        from retail.services import accept_quotation

        quotation = self._quotation(valid_until=self.today - datetime.timedelta(days=1))
        with self.assertRaises(ValueError):
            accept_quotation(quotation, branch=self.branch)
        quotation.refresh_from_db()
        self.assertEqual(quotation.status, "EXPIRED")
