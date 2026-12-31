"""دفعة 10 — محتمل: تحويل عرض سعر بلا قفل صف يكرر أمر البيع.

تحويلان متزامنان لنفس العرض المقبول كانا يمرّان معًا (كلٌّ يقرأ
«مقبول» قبل أن يكتب الآخر «محوَّل») فيُنشأ أمرا بيع لنفس العرض.
الحارس: القفل يرى الحالة بعد الأول فيُرفض الثاني.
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
from retail.models import Product, SalesOrder, SalesQuotation
from retail.services import convert_quotation_to_order


def make_company():
    company = create_company_with_setup(name="شركة تحويل عرض السعر")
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


class QuotationConversionLockTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل", opening_balance=Decimal("0"))
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف",
            sku="QL-1",
            purchase_price=Decimal("100"),
            sale_price=Decimal("150"),
        )
        cls.quotation = SalesQuotation.objects.create(
            company=cls.company,
            branch=cls.branch,
            customer=cls.customer,
            number="Q-1",
            quotation_date=datetime.date.today(),
            status=SalesQuotation.Status.ACCEPTED,
        )
        cls.quotation.lines.create(
            product=cls.product, quantity=Decimal("2"), unit_price=Decimal("150"), tax_rate=Decimal("0")
        )

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.quotation.refresh_from_db()

    def test_second_conversion_is_refused(self):
        convert_quotation_to_order(self.quotation, created_by=self.user)
        # نسخة قديمة محمّلة قبل التحويل تحمل «مقبول» — القفل يقرأ الحالة
        # الفعلية من قاعدة البيانات فيرفض التحويل الثاني.
        stale = SalesQuotation.objects.get(pk=self.quotation.pk)
        stale.status = SalesQuotation.Status.ACCEPTED
        with self.assertRaises(ValueError):
            convert_quotation_to_order(stale, created_by=self.user)
        self.assertEqual(SalesOrder.objects.filter(quotation=self.quotation).count(), 1)
