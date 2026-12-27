"""عزل الكائن بين الشركات: 404 لا 403 (بند م١٠ — إعادة فحص الجزء ب، ٢٧ ديسمبر ٢٠٢٦).

البند: مستخدم شركة (ب) على كائن شركة (أ) كان يرد 403 في الحذف/التعديل و404
في القراءة — فيعرف من رقم الملف أنه موجود. القاعدة المعتمدة:

  * فعل مدعوم على الكائن ⇒ 404 دائمًا خارج الشركة، والكائن لا يتغيّر ولا يُحذف.
  * فعل غير مدعوم أصلًا على الـViewSet ⇒ 405 للكل (للموجود وللمجهول)، فلا كشف.

التغطية على مستويين:
  1) بنيوي: كل ViewSet على نموذج فيه شركة يرث ``CompanyScopedMixin`` — فالفقد
     مستقبلًا (ViewSet جديد بلا نطاق) يفشل هنا قبل أن يصبح تسريبًا.
  2) سلوكي: كائنات حقيقية لشركتين، وكل الأفعال الثلاثة على كائن الشركة الأخرى.

الاستثناء الوحيد المقصود: ``CompanyBackupViewSet`` (نسخ كل الشركات، لمشرف
البرنامج وحده عبر ``SystemBackupAdmin``).
"""

from decimal import Decimal

from django.test import TestCase
from django.urls import resolve, reverse
from rest_framework.test import APIClient

from accounting.services import seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import activate_activity, activate_core_modules
from partners.services import create_customer_with_opening
from permissions.services import assign_role, seed_default_roles
from retail.models import Product

# ViewSets خارج النطاق بقصد — لا كائنات شركات يخدمها.
SCOPE_EXEMPT_VIEWSETS = {"CompanyBackupViewSet"}


def _company_with_admin(username):
    company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
    seed_default_chart(company)
    activate_core_modules(company)
    activate_activity(company, "retail")
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    user = User.objects.create_user(
        username=username, password="x", role=User.Role.ADMIN, company=company, branch=branch
    )
    assign_role(user, roles["admin"], company, None)
    return company, user


class CompanyObjectNotFoundTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company_a, cls.user_a = _company_with_admin("zz_admin_a")
        cls.company_b, cls.user_b = _company_with_admin("zz_admin_b")
        cls.customer = create_customer_with_opening(company=cls.company_a, name="عميل أ", opening_balance=0)
        cls.product = Product.objects.create(
            company=cls.company_a,
            name="صنف أ",
            sku="ZZ-A1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user_b)

    def _assert_foreign_object_hidden(self, name, obj):
        """قراءة/تعديل الكائن الأجنبي 404، والحذف 404 أو 405 (لو الفعل غير مدعوم أصلًا)."""
        url = reverse(name, kwargs={"pk": obj.pk})
        self.assertEqual(self.client.get(url).status_code, 404, f"{name}: القراءة كشفت الكائن")
        self.assertEqual(
            self.client.patch(url, {"name": "تعديل من شركة أخرى"}, format="json").status_code,
            404,
            f"{name}: التعديل لم يرد 404",
        )
        self.assertIn(self.client.delete(url).status_code, (404, 405), f"{name}: الحذف كشف الكائن")

    def test_customer_of_another_company_is_404_for_read_update_delete(self):
        self._assert_foreign_object_hidden("customer-detail", self.customer)
        self.customer.refresh_from_db()
        self.assertEqual(self.customer.name, "عميل أ")

    def test_product_of_another_company_is_404_for_read_update_delete(self):
        self._assert_foreign_object_hidden("product-detail", self.product)
        self.product.refresh_from_db()
        self.assertEqual(self.product.name, "صنف أ")

    def test_delete_is_not_silently_allowed_on_a_foreign_object(self):
        """الحذف على كائن شركة أخرى لا يمسّه: 404 أو 405، والصف باقٍ."""
        url = reverse("product-detail", kwargs={"pk": self.product.pk})
        self.assertEqual(self.client.delete(url).status_code, 404)
        self.assertTrue(Product.objects.filter(pk=self.product.pk).exists())

    def test_owner_company_still_reads_its_own_object(self):
        self.client.force_authenticate(user=self.user_a)
        url = reverse("customer-detail", kwargs={"pk": self.customer.pk})
        self.assertEqual(self.client.get(url).status_code, 200)

    def test_every_company_scoped_viewset_keeps_the_scope_mixin(self):
        """حارس بنيوي: أي ViewSet جديد على نموذج فيه شركة لازم يرث النطاق."""
        from django.urls import get_resolver

        from core.permissions import CompanyScopedMixin

        missing = []

        def walk(resolver):
            for pattern in resolver.url_patterns:
                if hasattr(pattern, "url_patterns"):
                    walk(pattern)
                elif pattern.name and pattern.name.endswith("-detail"):
                    try:
                        match = resolve(reverse(pattern.name, kwargs={"pk": 1}))
                    except Exception:
                        continue
                    view = getattr(match.func, "cls", None)
                    if view is None or view.__name__ in SCOPE_EXEMPT_VIEWSETS:
                        continue
                    model = getattr(getattr(view, "queryset", None), "model", None)
                    if model is None or not any(f.name == "company" for f in model._meta.get_fields()):
                        continue
                    if not issubclass(view, CompanyScopedMixin):
                        missing.append(f"{view.__module__}.{view.__name__} ({model.__name__})")

        walk(get_resolver())
        self.assertEqual(missing, [], "ViewSets على نماذج شركات بلا CompanyScopedMixin")
