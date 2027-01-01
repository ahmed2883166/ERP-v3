"""دفعة 10 — محتمل: باركود "" مكرر يرد 500 بدل حفظ الصنف بلا باركود."""

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from modules.services import activate_activity, activate_core_modules
from permissions.services import assign_role, seed_default_roles


def make_company():
    company = create_company_with_setup(name="شركة الباركود الفارغ")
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


class BlankBarcodeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _create(self, sku, barcode):
        return self.client.post(
            "/api/retail/products/",
            {
                "name": f"صنف {sku}",
                "sku": sku,
                "barcode": barcode,
                "purchase_price": "10",
                "sale_price": "20",
            },
            format="json",
        )

    def test_two_products_with_blank_barcode_are_saved(self):
        first = self._create("P1", "")
        self.assertEqual(first.status_code, 201, first.content)
        second = self._create("P2", "")
        self.assertEqual(second.status_code, 201, second.content)
        third = self._create("P3", "   ")
        self.assertEqual(third.status_code, 201, third.content)

    def test_duplicate_real_barcode_still_rejected(self):
        self.assertEqual(self._create("P4", "12345").status_code, 201)
        dup = self._create("P5", "12345")
        self.assertEqual(dup.status_code, 400, dup.content)
