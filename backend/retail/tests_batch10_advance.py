"""دفعة 10 — دفعات العملاء المقدمة: الربط المحاسبي بالفاتورة (محدَّث 15 ديسمبر).

النسخة الأولى من هذه الدفعة أضافت حقلًا مرجعيًا sales_invoice على
الاعتراف، فكان يُعترف بالإيراد من الدفعة ثم تُرحَّل الفاتورة بالإيراد
نفسه فيتضاعف الإيراد وتبقى ذمة العميل رغم سداده. أُبطل ذلك المسار:
الاعتراف مقابل فاتورة مرفوض، والبديل تخصيص حقيقي بمبلغ
(CustomerAdvanceAllocation): مدين 2140 / دائن 1100، والإيراد يُعترف به
في قيد الفاتورة وحده. الاعتراف بلا فاتورة يبقى قرارًا محاسبيًا
بصلاحية أعلى (allow_unlinked) — الاختبارات الكاملة في
tests_dec15_advance_allocation.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from modules.services import activate_activity, activate_core_modules
from partners.services import create_customer_with_opening
from permissions.services import assign_role, seed_default_roles
from retail.costing import receive_stock
from retail.models import CustomerAdvance, Product, SalesInvoice
from retail.services import allocate_customer_advance, recognize_customer_advance
from accounting.services import get_account
from treasury.models import TreasuryAccount


def make_company():
    company = create_company_with_setup(name="شركة اعتراف الدفعة المقدمة")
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


class AdvanceRecognitionInvoiceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل", opening_balance=Decimal("0"))
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف",
            sku="ADV-1",
            purchase_price=Decimal("100"),
            sale_price=Decimal("150"),
        )
        receive_stock(
            company=cls.company,
            branch=cls.branch,
            product=cls.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("100"),
            created_by=cls.user,
        )
        cls.today = datetime.date.today()
        cls.invoice = SalesInvoice.objects.create(
            company=cls.company,
            branch=cls.branch,
            customer=cls.customer,
            number="SI-ADV-1",
            invoice_date=cls.today,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
        )
        cls.invoice.lines.create(
            product=cls.product, quantity=Decimal("2"), unit_price=Decimal("150"), tax_rate=Decimal("0")
        )
        cls.invoice.subtotal = Decimal("300")
        cls.invoice.total = Decimal("300")
        cls.invoice.save(update_fields=["subtotal", "total"])
        cls.cash = TreasuryAccount.objects.create(
            company=cls.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(cls.company, "1000"),
        )
        cls.advance = CustomerAdvance.objects.create(
            company=cls.company,
            branch=cls.branch,
            treasury_account=cls.cash,
            customer=cls.customer,
            number="CA-ADV-1",
            advance_date=cls.today,
            amount=Decimal("500"),
        )

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.advance.refresh_from_db()
        self.invoice.refresh_from_db()

    def test_recognition_against_invoice_refused(self):
        # الربط المرجعي القديم أُبطل: لا إيراد من دفعة مقابل فاتورة.
        with self.assertRaises(ValueError) as ctx:
            recognize_customer_advance(
                self.advance, amount=Decimal("300"), sales_invoice=self.invoice, created_by=self.user
            )
        self.assertIn("خصّص الدفعة", str(ctx.exception))

    def test_allocation_above_invoice_remaining_refused(self):
        # الفاتورة مسودة: التخصيص بعد الترحيل فقط.
        with self.assertRaises(ValueError) as ctx:
            allocate_customer_advance(self.advance, invoice=self.invoice, amount=Decimal("300"), created_by=self.user)
        self.assertIn("غير مرحّلة", str(ctx.exception))

    def test_unlinked_requires_higher_permission(self):
        with self.assertRaises(ValueError) as ctx:
            recognize_customer_advance(self.advance, amount=Decimal("100"), created_by=self.user, allow_unlinked=False)
        self.assertIn("فاتورة", str(ctx.exception))
        # المسار القديم شغال لما الصلاحية تسمح.
        recognition = recognize_customer_advance(
            self.advance, amount=Decimal("100"), created_by=self.user, allow_unlinked=True
        )
        self.assertIsNone(recognition.sales_invoice_id)
