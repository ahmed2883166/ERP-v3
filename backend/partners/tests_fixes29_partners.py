"""fixes29 — دفعة الشركاء: بذر شروط السداد بأمان، حذف محروس، افتراضي واحد،
حدود الخصم/الائتمان، صلاحية محاسبية لتعديل الرصيد الافتتاحي، وis_active لا يُسقط.
"""

from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import seed_default_chart
from core.models import User
from core.services import create_company_with_setup, create_fiscal_year
from modules.services import activate_core_modules
from partners.models import Customer, PaymentTerm, Supplier
from partners.services import create_customer_with_opening, ensure_default_payment_terms
from permissions.models import Permission, Role, RolePermission
from permissions.services import assign_role, seed_default_roles

TERMS_URL = "/api/partners/payment-terms/"
CUSTOMERS_URL = "/api/partners/customers/"
SUPPLIERS_URL = "/api/partners/suppliers/"


def _make_role(company, code, pairs):
    role = Role.objects.create(company=company, code=code, name_ar=code)
    for module_code, action in pairs:
        permission = Permission.objects.get(module__code=module_code, action=action)
        RolePermission.objects.create(role=role, permission=permission)
    return role


class PartnersBatchBase(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name="شركة الشركاء", currency_code="EGP", country="EG")
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        self.roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        create_fiscal_year(self.company, 2026)
        create_fiscal_year(self.company, 2027)
        self.admin = self._user("admin", self.roles["admin"])
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)

    def _user(self, username, role):
        user = User.objects.create_user(
            username=username, password="x", role=User.Role.ADMIN, company=self.company, branch=self.branch
        )
        assign_role(user, role, self.company, self.branch)
        return user


class PaymentTermSeedingTests(PartnersBatchBase):
    def test_default_terms_seeded_once(self):
        terms = ensure_default_payment_terms(self.company)
        self.assertEqual(len(terms), 5)
        # نداء ثانٍ (كما يفعل GET) لا يضيف شيئًا ولا يرمي IntegrityError.
        ensure_default_payment_terms(self.company)
        resp = self.client.get(TERMS_URL)
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(len(resp.data), 5)
        self.assertEqual(PaymentTerm.objects.filter(company=self.company, is_default=True).count(), 1)

    def test_second_default_switches_instead_of_500(self):
        ensure_default_payment_terms(self.company)
        resp = self.client.post(TERMS_URL, {"name": "آجل 90 يومًا", "days": 90, "is_default": True}, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(PaymentTerm.objects.filter(company=self.company, is_default=True).count(), 1)
        self.assertTrue(PaymentTerm.objects.get(pk=resp.data["id"]).is_default)

    def test_patch_to_default_switches_too(self):
        ensure_default_payment_terms(self.company)
        term = PaymentTerm.objects.filter(company=self.company, is_default=False).first()
        resp = self.client.patch(f"{TERMS_URL}{term.pk}/", {"is_default": True}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(PaymentTerm.objects.filter(company=self.company, is_default=True).count(), 1)
        self.assertTrue(PaymentTerm.objects.get(pk=term.pk).is_default)


class PaymentTermDeleteTests(PartnersBatchBase):
    def test_default_term_cannot_be_deleted(self):
        ensure_default_payment_terms(self.company)
        default = PaymentTerm.objects.get(company=self.company, is_default=True)
        resp = self.client.delete(f"{TERMS_URL}{default.pk}/")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertTrue(PaymentTerm.objects.filter(pk=default.pk).exists())

    def test_term_used_by_partner_cannot_be_deleted(self):
        ensure_default_payment_terms(self.company)
        term = PaymentTerm.objects.filter(company=self.company, is_default=False).first()
        create_customer_with_opening(company=self.company, name="عميل", payment_term=term)
        Supplier.objects.create(company=self.company, name="مورّد", payment_term=term)
        resp = self.client.delete(f"{TERMS_URL}{term.pk}/")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("2", str(resp.data["detail"]))
        self.assertTrue(PaymentTerm.objects.filter(pk=term.pk).exists())
        self.assertEqual(Customer.objects.get(name="عميل").payment_term_id, term.pk)

    def test_delete_needs_delete_permission_not_edit(self):
        term = PaymentTerm.objects.create(company=self.company, name="آجل 45", days=45)
        editor_role = _make_role(
            self.company, "partners_editor", [("partners", "view"), ("partners", "edit"), ("core", "view")]
        )
        editor = self._user("editor", editor_role)
        self.client.force_authenticate(user=editor)
        resp = self.client.delete(f"{TERMS_URL}{term.pk}/")
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertTrue(PaymentTerm.objects.filter(pk=term.pk).exists())
        self.client.force_authenticate(user=self.admin)
        resp = self.client.delete(f"{TERMS_URL}{term.pk}/")
        self.assertEqual(resp.status_code, 204, resp.content)
        self.assertFalse(PaymentTerm.objects.filter(pk=term.pk).exists())


class CustomerLimitsTests(PartnersBatchBase):
    def test_negative_discount_or_credit_limit_refused(self):
        for payload in ({"discount_fixed": "-1"}, {"discount_percent": "101"}, {"credit_limit": "-5"}):
            resp = self.client.post(CUSTOMERS_URL, {"name": "عميل", **payload}, format="json")
            self.assertEqual(resp.status_code, 400, resp.content)
        self.assertFalse(Customer.objects.filter(name="عميل").exists())

    def test_create_keeps_is_active_false(self):
        resp = self.client.post(CUSTOMERS_URL, {"name": "عميل موقوف", "is_active": False}, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertFalse(Customer.objects.get(pk=resp.data["id"]).is_active)
        resp = self.client.post(SUPPLIERS_URL, {"name": "مورّد موقوف", "is_active": False}, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertFalse(Supplier.objects.get(pk=resp.data["id"]).is_active)


class OpeningAdjustmentPermissionTests(PartnersBatchBase):
    def test_customer_adjust_requires_accounting_post(self):
        customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=Decimal("1000"))
        edit_only = _make_role(
            self.company, "partners_edit_only", [("partners", "view"), ("partners", "edit"), ("core", "view")]
        )
        self.client.force_authenticate(user=self._user("editor2", edit_only))
        url = f"{CUSTOMERS_URL}{customer.pk}/adjust-opening-balance/"
        resp = self.client.post(url, {"new_opening_balance": "2000", "reason": "تصحيح"}, format="json")
        self.assertEqual(resp.status_code, 403, resp.content)
        customer.refresh_from_db()
        self.assertEqual(customer.opening_balance, Decimal("1000"))

        with_post = _make_role(
            self.company,
            "partners_and_post",
            [("partners", "view"), ("partners", "edit"), ("accounting", "post"), ("core", "view")],
        )
        self.client.force_authenticate(user=self._user("accountant2", with_post))
        resp = self.client.post(url, {"new_opening_balance": "2000", "reason": "تصحيح"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        customer.refresh_from_db()
        self.assertEqual(customer.opening_balance, Decimal("2000"))

    def test_supplier_adjust_requires_accounting_post(self):
        supplier = Supplier.objects.create(company=self.company, name="مورّد", opening_balance=Decimal("1000"))
        edit_only = _make_role(
            self.company, "partners_edit_only_s", [("partners", "view"), ("partners", "edit"), ("core", "view")]
        )
        self.client.force_authenticate(user=self._user("editor3", edit_only))
        url = f"{SUPPLIERS_URL}{supplier.pk}/adjust-opening-balance/"
        resp = self.client.post(url, {"new_opening_balance": "2000", "reason": "تصحيح"}, format="json")
        self.assertEqual(resp.status_code, 403, resp.content)
        supplier.refresh_from_db()
        self.assertEqual(supplier.opening_balance, Decimal("1000"))
