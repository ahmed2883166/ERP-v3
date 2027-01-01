"""البيان الجمركي معزول بفرع شحنته (مراجعة ١٩ ديسمبر).

``CustomsDeclarationViewSet`` كان مصفّى بالشركة فقط: مستخدم فرع يقرأ
بيانات جمركية وضريبية لشحنات فرع آخر ويعدّلها ويحذفها.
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

from .models import CustomsDeclaration, Shipment, ShipmentLine


class CustomsBranchScopeTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name="شركة جمارك — عزل")
        # عبور رأس السنة: قيود ٢٠٢٦ تحتاج فترتها مفتوحة (إعداد اختبارات فقط).
        open_rollover_periods(self.company)
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        activate_activity(self.company, "foreigntrade")
        self.roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.branch2 = Branch.objects.create(company=self.company, name="فرع الجمارك التاني")
        self.limited = User.objects.create_user(
            username="customs-branch-user",
            password="pass12345",
            role=User.Role.ACCOUNTANT,
            company=self.company,
            branch=self.branch,
        )
        assign_role(self.limited, self.roles["accountant"], self.company, self.branch)
        for permission in Permission.objects.filter(module__code="foreigntrade"):
            RolePermission.objects.get_or_create(role=self.roles["accountant"], permission=permission)
        self.supplier = Supplier.objects.create(company=self.company, name="مورّد جمارك")
        self.product = Product.objects.create(
            company=self.company, name="صنف جمارك", sku="CUS-B-1", purchase_price=Decimal("500")
        )
        self.other_shipment = Shipment.objects.create(
            company=self.company,
            branch=self.branch2,
            supplier=self.supplier,
            reference="شحنة جمارك فرع تاني",
            shipping_date=datetime.date(2026, 12, 1),
            exchange_rate=Decimal("50"),
            status=Shipment.Status.ARRIVED,
        )
        ShipmentLine.objects.create(
            shipment=self.other_shipment, product=self.product, quantity=Decimal("10"), unit_price=Decimal("10")
        )
        self.other_declaration = CustomsDeclaration.objects.create(
            shipment=self.other_shipment,
            declaration_no="CD-OTHER",
            declaration_date=datetime.date(2026, 12, 9),
            duty_amount=Decimal("500"),
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.limited)

    def test_other_branch_declarations_are_not_listed(self):
        response = self.client.get("/api/foreigntrade/customs/")

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        rows = payload["results"] if isinstance(payload, dict) else payload
        self.assertEqual(rows, [])

    def test_other_branch_declaration_cannot_be_edited(self):
        response = self.client.patch(
            f"/api/foreigntrade/customs/{self.other_declaration.pk}/",
            {"duty_amount": "1.00"},
            format="json",
        )

        self.assertIn(response.status_code, (403, 404))
        self.other_declaration.refresh_from_db()
        self.assertEqual(self.other_declaration.duty_amount, Decimal("500.00"))

    def test_declaration_cannot_be_created_on_other_branch_shipment(self):
        response = self.client.post(
            "/api/foreigntrade/customs/",
            {"shipment": self.other_shipment.pk, "declaration_no": "CD-NEW", "duty_amount": "100"},
            format="json",
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(CustomsDeclaration.objects.filter(declaration_no="CD-NEW").count(), 0)

    def test_own_branch_declaration_is_accepted(self):
        own = Shipment.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            reference="شحنة جمارك فرعي",
            shipping_date=datetime.date(2026, 12, 1),
            exchange_rate=Decimal("50"),
            status=Shipment.Status.ARRIVED,
        )
        ShipmentLine.objects.create(
            shipment=own, product=self.product, quantity=Decimal("10"), unit_price=Decimal("10")
        )

        response = self.client.post(
            "/api/foreigntrade/customs/",
            {"shipment": own.pk, "declaration_no": "CD-OWN", "duty_amount": "100"},
            format="json",
        )

        self.assertEqual(response.status_code, 201, response.content)
