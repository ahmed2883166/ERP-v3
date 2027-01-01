"""الاعتماد المستندي لا يُربط بشحنة فرع آخر (مراجعة ١٩ ديسمبر).

قائمة الاعتمادات مصفّاة بفرع المستخدم، فاعتماد فرع مربوط بشحنة فرع آخر
يعرض شحنة لا تخص الفرع ولا يمكن للمستخدم فتحها من قائمة الشحنات.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import seed_default_chart
from core.models import Currency, User
from core.services import create_company_with_setup
from core.test_support import open_rollover_periods
from modules.services import activate_activity, activate_core_modules
from partners.models import Supplier
from permissions.services import assign_role, seed_default_roles

from .models import Shipment


class LetterOfCreditBranchTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name="شركة اعتمادات — مراجعة")
        # عبور رأس السنة: قيود ٢٠٢٦ تحتاج فترتها مفتوحة (إعداد اختبارات فقط).
        open_rollover_periods(self.company)
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        activate_activity(self.company, "foreigntrade")
        self.roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.other_branch = self.company.branches.create(name="فرع الاعتمادات")
        self.admin = User.objects.create_user(
            username="lc-admin",
            password="pass12345",
            role=User.Role.ADMIN,
            company=self.company,
            branch=self.branch,
        )
        assign_role(self.admin, self.roles["admin"], self.company, self.branch)
        self.supplier = Supplier.objects.create(company=self.company, name="مورّد اعتماد")
        self.currency = Currency.objects.get(pk=self.company.currency_id)
        self.other_shipment = Shipment.objects.create(
            company=self.company,
            branch=self.other_branch,
            supplier=self.supplier,
            reference="شحنة الفرع التاني",
            shipping_date=datetime.date(2026, 12, 1),
            exchange_rate=Decimal("50"),
            status=Shipment.Status.DRAFT,
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)

    def _payload(self, **overrides):
        payload = {
            "company": self.company.pk,
            "branch": self.branch.pk,
            "number": "LC-1",
            "bank_name": "بنك الاختبار",
            "supplier": self.supplier.pk,
            "currency": self.currency.pk,
            "amount": "10000.00",
            "open_date": "2026-12-01",
            "expiry_date": "2027-03-01",
        }
        payload.update(overrides)
        return payload

    def test_other_branch_shipment_is_refused(self):
        response = self.client.post(
            "/api/foreigntrade/letters-of-credit/",
            self._payload(shipment=self.other_shipment.pk),
            format="json",
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn("shipment", response.json())

    def test_same_branch_shipment_is_accepted(self):
        same = Shipment.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            reference="شحنة الفرع نفسه",
            shipping_date=datetime.date(2026, 12, 1),
            exchange_rate=Decimal("50"),
            status=Shipment.Status.DRAFT,
        )

        response = self.client.post(
            "/api/foreigntrade/letters-of-credit/",
            self._payload(shipment=same.pk),
            format="json",
        )

        self.assertEqual(response.status_code, 201, response.content)
