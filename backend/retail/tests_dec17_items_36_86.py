"""بندان من إعادة عدّ ١٧ ديسمبر: ٣٦ (خصم منبع بوليصة بلا سقف) و٨٦ (حدود خصم ميتة).

٣٦: فاتورة البوليصة تحمل `wht_rate` قابلًا للضبط قبل الترحيل (مقصود)، لكن
بلا سقف: 250% تقلب الصافي سالبًا وتُرحّل قيدًا بمبلغ غير معنى.
٨٦: حدود خصم فاتورة/أمر الشراء ودفعة المورّد كانت معروضة في السياسة بينما
المستندات نفسها بلا حقل خصم — مفتاح بلا أثر.
"""

import datetime
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import seed_default_chart
from approvals.serializers import DiscountApprovalPolicySerializer
from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import activate_activity, activate_core_modules
from partners.services import create_customer_with_opening
from permissions.services import assign_role, seed_default_roles
from retail.models import SalesInvoice
from retail.serializers import SalesInvoiceSerializer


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


class WaybillWithholdingCapTests(TestCase):
    """بند ٣٦ — خصم المنبع بلا سقف على فاتورة بوليصة مسودة."""

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=0)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _body(self, wht_rate):
        return {
            "branch": self.branch.pk,
            "customer": self.customer.pk,
            "invoice_date": str(datetime.date.today()),
            "payment_method": SalesInvoice.PaymentMethod.CREDIT,
            "wht_rate": str(wht_rate),
            "lines": [{"product": None, "quantity": "1", "unit_price": "1000"}],
        }

    def test_withholding_rate_above_100_is_refused(self):
        serializer = SalesInvoiceSerializer(
            data={
                "branch": self.branch.pk,
                "customer": self.customer.pk,
                "invoice_date": str(datetime.date.today()),
                "payment_method": SalesInvoice.PaymentMethod.CREDIT,
                "wht_rate": "250",
                "lines": [{"quantity": "1", "unit_price": "1000", "description": "نقل"}],
            },
            context={"request": None},
        )
        # المنتج مطلوب في بند الفاتورة، فالفحص المطلوب هنا على wht_rate
        # يُجرّب قبل التحقق الكامل: التحقق يرجع خطأ wht_rate.
        serializer.is_valid()
        self.assertIn("wht_rate", serializer.errors)

    def test_database_refuses_withholding_rate_above_100(self):
        invoice = SalesInvoice(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number="SI-WHT-1",
            invoice_date=datetime.date.today(),
            wht_rate=Decimal("250"),
        )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                invoice.save()


class DeadDiscountCapsTests(TestCase):
    """بند ٨٦ — حدود خصم على مستندات بلا حقل خصم."""

    def setUp(self):
        self.company, self.branch, self.user = make_company()

    def test_purchase_invoice_cap_is_refused(self):
        serializer = DiscountApprovalPolicySerializer(
            data={"purchase_max_discount_pct": "10"},
            context={"request": None},
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn("purchase_max_discount_pct", serializer.errors)

    def test_order_and_payment_caps_are_refused(self):
        serializer = DiscountApprovalPolicySerializer(
            data={
                "order_max_discount_amount": "500",
                "payment_max_discount_pct": "5",
            },
            context={"request": None},
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn("order_max_discount_amount", serializer.errors)
        self.assertIn("payment_max_discount_pct", serializer.errors)

    def test_sales_cap_still_accepted(self):
        serializer = DiscountApprovalPolicySerializer(
            data={"sales_max_discount_pct": "10", "purchase_max_discount_pct": "0"},
            context={"request": None},
        )
        self.assertTrue(serializer.is_valid(), serializer.errors)
