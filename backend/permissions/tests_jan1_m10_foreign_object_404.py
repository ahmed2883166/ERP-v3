"""م١٠ — كائن شركة أخرى على مسار تفصيلي: 404 لا 403.

بند أمني في «إعادة فحص الجزء ب» (٢٧ ديسمبر): حذف/تعديل مستند يخص شركة
أخرى كان يرد 403 بينما القراءة ترد 404، فيستنتج المستخدم من فرق الردين أن
الرقم موجود. المطلوب: **كل** فعل على كائن خارج الشركة يرد 404 مثل القراءة.

السبب أن رفض الصلاحية يقع في `has_permission` قبل قراءة الكائن، فالرد 403
حتى لرقم لا وجود له — لكنه 403 أيضًا لرقم موجود، وهذا هو الكشف. الإصلاح
في `permissions/permissions.py`: قبل رفض الصلاحية يُفحص وجود الكائن بنطاق
الـViewSet نفسه (شركة/فرع)، وإن لم يوجد فالجواب «غير موجود».

الاختبار يغطي ثلاثة موديولات (partners · retail · warehouses) لأن الإصلاح
مركزي: كل ViewSet له `permission_map` يسلك المسار نفسه. ويؤكد في المقابل أن
الرفض الحقيقي على مستند الشركة نفسها بقي 403 يسمّي الصلاحية الناقصة.
"""

from django.test import TestCase
from rest_framework.test import APIClient

from core.models import User
from core.services import create_company_with_setup
from partners.models import Customer
from permissions.services import assign_role, seed_default_roles
from retail.models import Product
from warehouses.models import Warehouse


class ForeignDocumentIsNotFoundTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company_a = create_company_with_setup(name="شركة أ")
        cls.company_b = create_company_with_setup(name="شركة ب")
        roles_a = seed_default_roles(cls.company_a)
        branch_a = cls.company_a.branches.filter(is_main=True).first()
        branch_b = cls.company_b.branches.filter(is_main=True).first()
        # مستخدم بصلاحية عرض فقط: كل كتابة تُرفض بالصلاحية، فتُختبر حالة
        # «الرفض قبل قراءة الكائن» — وهي موضع الكشف.
        cls.viewer = User.objects.create_user(
            username="viewer-m10",
            password="pass1234",
            role=User.Role.VIEWER,
            company=cls.company_a,
            branch=branch_a,
        )
        assign_role(cls.viewer, roles_a["viewer"], cls.company_a, branch_a)
        cls.customer_b = Customer.objects.create(company=cls.company_b, name="عميل ب")
        cls.product_b = Product.objects.create(company=cls.company_b, name="صنف ب", sku="SKU-B", image="")
        cls.warehouse_b = Warehouse.objects.create(
            company=cls.company_b,
            branch=branch_b,
            code="WH-B",
            name="مخزن ب",
            address="",
            notes="",
        )
        # نظير في شركة المستخدم: الرفض الحقيقي يجب أن يبقى 403.
        cls.customer_a = Customer.objects.create(company=cls.company_a, name="عميل أ")
        cls.product_a = Product.objects.create(company=cls.company_a, name="صنف أ", sku="SKU-A", image="")

    def _client(self):
        client = APIClient()
        client.force_authenticate(user=self.viewer)
        return client

    # ——— partners ———
    def test_foreign_customer_patch_is_not_found(self):
        resp = self._client().patch(f"/api/partners/customers/{self.customer_b.pk}/", {"name": "تعديل"}, format="json")
        self.assertEqual(resp.status_code, 404, resp.content)
        self.customer_b.refresh_from_db()
        self.assertEqual(self.customer_b.name, "عميل ب")

    def test_absent_customer_answers_like_the_foreign_one(self):
        resp = self._client().patch("/api/partners/customers/999999/", {"name": "تعديل"}, format="json")
        self.assertEqual(resp.status_code, 404, resp.content)

    def test_foreign_customer_delete_does_not_reveal_existence(self):
        # الحذف غير مسموح أصلًا في CustomerViewSet: نفس الرد (405) لرقم
        # شركة أخرى ولرقم غير موجود — لا 403 يكشف أحدهما.
        client = self._client()
        foreign = client.delete(f"/api/partners/customers/{self.customer_b.pk}/")
        absent = client.delete("/api/partners/customers/999999/")
        self.assertEqual(foreign.status_code, absent.status_code, foreign.content)
        self.assertIn(foreign.status_code, (404, 405), foreign.content)
        self.assertTrue(Customer.objects.filter(pk=self.customer_b.pk).exists())

    def test_own_customer_patch_still_denied_by_permission(self):
        resp = self._client().patch(f"/api/partners/customers/{self.customer_a.pk}/", {"name": "تعديل"}, format="json")
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertIn("partners:edit", resp.content.decode())

    # ——— retail ———
    def test_foreign_product_patch_is_not_found(self):
        resp = self._client().patch(f"/api/retail/products/{self.product_b.pk}/", {"name": "تعديل"}, format="json")
        self.assertEqual(resp.status_code, 404, resp.content)

    def test_own_product_patch_still_denied_by_permission(self):
        resp = self._client().patch(f"/api/retail/products/{self.product_a.pk}/", {"name": "تعديل"}, format="json")
        self.assertEqual(resp.status_code, 403, resp.content)

    # ——— warehouses ———
    def test_foreign_warehouse_patch_is_not_found(self):
        resp = self._client().patch(
            f"/api/warehouses/warehouses/{self.warehouse_b.pk}/", {"name": "تعديل"}, format="json"
        )
        self.assertEqual(resp.status_code, 404, resp.content)
