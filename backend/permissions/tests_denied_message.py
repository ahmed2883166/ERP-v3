"""dec18: رسالة 403 تسمّي الصلاحية المطلوبة — ورسالة خاصة بشاشات المرتبات.

قبل التعديل كانت كل 403 تحمل نصًا واحدًا عامًا («ليس لديك صلاحية تنفيذ
هذا الإجراء»)، فلا يعرف المستخدم أي صلاحية ينقصه ولا ممن يطلبها.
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
from retail.models import Product, SalesInvoice, SalesInvoiceLine, Stock
from treasury.models import TreasuryAccount
from warehouses.models import Warehouse


def _setup(activate_retail=True):
    company = create_company_with_setup(name=f"شركة رسالة الرفض {datetime.datetime.now():%H%M%S%f}")
    seed_default_chart(company)
    activate_core_modules(company)
    if activate_retail:
        activate_activity(company, "retail")
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    admin = User.objects.create_user(
        username=f"admin{company.pk}", password="x", role=User.Role.ADMIN, company=company, branch=branch
    )
    assign_role(admin, roles["admin"], company, branch)
    viewer = User.objects.create_user(
        username=f"viewer{company.pk}", password="x", role=User.Role.ACCOUNTANT, company=company, branch=branch
    )
    assign_role(viewer, roles["viewer"], company, branch)
    return company, branch, admin, viewer


class DeniedMessageTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.admin, cls.viewer = _setup()
        cls.cash = TreasuryAccount.objects.create(
            company=cls.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(cls.company, "1000"),
        )
        warehouse = Warehouse.objects.create(
            company=cls.company, branch=cls.branch, code="MAIN", name="الرئيسي", is_default=True
        )
        product = Product.objects.create(
            company=cls.company,
            name="صنف رسالة الرفض",
            sku="DENY1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        Stock.objects.create(
            company=cls.company, branch=cls.branch, product=product, warehouse=warehouse, quantity=Decimal("10")
        )
        customer = create_customer_with_opening(company=cls.company, name="عميل رسالة الرفض")
        cls.invoice = SalesInvoice.objects.create(
            company=cls.company,
            branch=cls.branch,
            customer=customer,
            number="INV-DENY",
            invoice_date=datetime.date.today(),
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            created_by=cls.admin,
        )
        SalesInvoiceLine.objects.create(
            invoice=cls.invoice,
            product=product,
            quantity=Decimal("1"),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )

    def setUp(self):
        self.client = APIClient()

    def _as_viewer(self):
        self.client.force_authenticate(user=self.viewer)

    def _as_admin(self):
        self.client.force_authenticate(user=self.admin)

    def test_posting_denied_names_the_permission(self):
        self._as_viewer()
        resp = self.client.post(f"/api/retail/invoices/{self.invoice.pk}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 403, resp.content)
        detail = str(resp.data["detail"])
        self.assertIn("الترحيل يحتاج صلاحية retail:post", detail)
        self.assertIn("اطلبها من مدير النظام", detail)

    def test_payroll_screens_say_excluded_by_decision(self):
        self._as_viewer()
        resp = self.client.get(f"/api/hr/payroll-cycles/?company={self.company.pk}")
        self.assertEqual(resp.status_code, 403, resp.content)
        detail = str(resp.data["detail"])
        self.assertIn("شاشات المرتبات مستثناة من دور «مشاهدة فقط»", detail)
        self.assertIn("بقرار من إعدادات الشركة", detail)
        self.assertIn("hr:view_payroll", detail)

    def test_payroll_reports_use_the_same_message(self):
        self._as_viewer()
        resp = self.client.get(f"/api/reports/payroll-tax/?company={self.company.pk}")
        self.assertEqual(resp.status_code, 403, resp.content)
        detail = str(resp.data["detail"])
        self.assertIn("مستثناة من دور «مشاهدة فقط»", detail)
        self.assertIn("reports:view_payroll", detail)

    def test_user_with_permission_is_unaffected(self):
        self._as_admin()
        resp = self.client.post(f"/api/retail/invoices/{self.invoice.pk}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_viewer_can_still_read_sales(self):
        self._as_viewer()
        resp = self.client.get(f"/api/retail/invoices/?company={self.company.pk}")
        self.assertEqual(resp.status_code, 200, resp.content)


class InactiveModuleMessageTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        # شركة بلا نشاط تجزئة: الوحدة معطّلة، والرفض سببه التفعيل لا الصلاحية.
        cls.company, cls.branch, cls.admin, _viewer = _setup(activate_retail=False)

    def test_inactive_module_is_named_as_such(self):
        client = APIClient()
        client.force_authenticate(user=self.admin)
        resp = client.get(f"/api/retail/products/?company={self.company.pk}")
        self.assertEqual(resp.status_code, 403, resp.content)
        detail = str(resp.data["detail"])
        self.assertIn("غير مفعّلة لهذه الشركة", detail)
        self.assertIn("شاشة الوحدات", detail)
