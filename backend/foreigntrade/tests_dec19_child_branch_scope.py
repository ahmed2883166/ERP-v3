"""بنود وتكاليف الشحنات معزولة بالفرع (مراجعة ١٩ ديسمبر).

``ShipmentLineViewSet`` و``ShipmentCostViewSet`` كانا مصفّيين بالشركة فقط:
مستخدم فرع يقرأ ويعدّل ويحذف بنود وتكاليف شحنات فرع آخر في نفس الشركة،
ويضيف بندًا لشحنة فرع آخر بـPOST.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import seed_default_chart
from core.models import Branch, User
from core.services import create_company_with_setup
from core.test_support import open_rollover_periods
from modules.services import activate_activity, activate_core_modules
from partners.models import Supplier
from permissions.models import Permission, RolePermission
from permissions.services import assign_role, seed_default_roles
from retail.models import Product

from .models import LetterOfCredit, Shipment, ShipmentCost, ShipmentLine


class ShipmentChildBranchScopeTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name="شركة بنود — عزل")
        # عبور رأس السنة: قيود ٢٠٢٦ تحتاج فترتها مفتوحة (إعداد اختبارات فقط).
        open_rollover_periods(self.company)
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        activate_activity(self.company, "foreigntrade")
        self.roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.branch2 = Branch.objects.create(company=self.company, name="فرع تاني")
        self.limited = User.objects.create_user(
            username="trade-branch-user",
            password="pass12345",
            role=User.Role.ACCOUNTANT,
            company=self.company,
            branch=self.branch,
        )
        assign_role(self.limited, self.roles["accountant"], self.company, self.branch)
        # المحاسب لا يأخذ صلاحيات الموديول افتراضيًا — تُمنح هنا لاختبار العزل لا الصلاحية.
        for permission in Permission.objects.filter(module__code="foreigntrade"):
            RolePermission.objects.get_or_create(role=self.roles["accountant"], permission=permission)
        self.supplier = Supplier.objects.create(company=self.company, name="مورّد عزل")
        self.product = Product.objects.create(
            company=self.company,
            name="صنف عزل",
            sku="SCOPE-1",
            purchase_price=Decimal("500"),
            sale_price=Decimal("700"),
            tax_rate=Decimal("0"),
        )
        self.other_shipment = Shipment.objects.create(
            company=self.company,
            branch=self.branch2,
            supplier=self.supplier,
            reference="شحنة الفرع التاني",
            shipping_date=datetime.date(2026, 12, 1),
            exchange_rate=Decimal("50"),
            status=Shipment.Status.DRAFT,
        )
        self.other_line = ShipmentLine.objects.create(
            shipment=self.other_shipment, product=self.product, quantity=Decimal("10"), unit_price=Decimal("10")
        )
        self.other_cost = ShipmentCost.objects.create(
            shipment=self.other_shipment, kind=ShipmentCost.Kind.FREIGHT, amount=Decimal("100")
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.limited)

    def test_other_branch_lines_are_not_listed(self):
        response = self.client.get("/api/foreigntrade/shipment-lines/")

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        rows = payload["results"] if isinstance(payload, dict) else payload
        self.assertEqual(rows, [])

    def test_other_branch_cost_is_not_listed(self):
        response = self.client.get("/api/foreigntrade/shipment-costs/")

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        rows = payload["results"] if isinstance(payload, dict) else payload
        self.assertEqual(rows, [])

    def test_other_branch_line_cannot_be_edited(self):
        response = self.client.patch(
            f"/api/foreigntrade/shipment-lines/{self.other_line.pk}/",
            {"quantity": "99"},
            format="json",
        )

        self.assertIn(response.status_code, (403, 404))
        self.other_line.refresh_from_db()
        self.assertEqual(self.other_line.quantity, Decimal("10"))

    def test_line_cannot_be_added_to_other_branch_shipment(self):
        response = self.client.post(
            "/api/foreigntrade/shipment-lines/",
            {"shipment": self.other_shipment.pk, "product": self.product.pk, "quantity": "5", "unit_price": "10"},
            format="json",
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(ShipmentLine.objects.filter(shipment=self.other_shipment).count(), 1)

    def test_own_branch_line_is_accepted(self):
        own = Shipment.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            reference="شحنة فرعي",
            shipping_date=datetime.date(2026, 12, 1),
            exchange_rate=Decimal("50"),
            status=Shipment.Status.DRAFT,
        )

        response = self.client.post(
            "/api/foreigntrade/shipment-lines/",
            {"shipment": own.pk, "product": self.product.pk, "quantity": "5", "unit_price": "10"},
            format="json",
        )

        self.assertEqual(response.status_code, 201, response.content)


class CancelledLetterOfCreditTests(TestCase):
    """اعتماد ملغي لا يعود مفتوحًا (قرار ١٩ ديسمبر)."""

    def setUp(self):
        self.company = create_company_with_setup(name="شركة اعتماد ملغي")
        # عبور رأس السنة: قيود ٢٠٢٦ تحتاج فترتها مفتوحة (إعداد اختبارات فقط).
        open_rollover_periods(self.company)
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        activate_activity(self.company, "foreigntrade")
        self.roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.admin = User.objects.create_user(
            username="lc-cancel-admin",
            password="pass12345",
            role=User.Role.ADMIN,
            company=self.company,
            branch=self.branch,
        )
        assign_role(self.admin, self.roles["admin"], self.company, self.branch)
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)
        self.lc = LetterOfCredit.objects.create(
            company=self.company,
            branch=self.branch,
            number="LC-CANCEL-1",
            bank_name="بنك الإلغاء",
            amount=Decimal("5000"),
            status=LetterOfCredit.Status.CANCELLED,
        )

    def test_cancelled_letter_of_credit_cannot_reopen(self):
        response = self.client.patch(
            f"/api/foreigntrade/letters-of-credit/{self.lc.pk}/",
            {"status": "OPEN"},
            format="json",
        )

        self.assertEqual(response.status_code, 400)
        self.lc.refresh_from_db()
        self.assertEqual(self.lc.status, "CANCELLED")
