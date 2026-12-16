"""endpoint عكس تحويل مخازن مرحّل (POST /api/warehouses/transfers/{id}/reverse/).

النقص اللي اتقفل: الخدمة reverse_warehouse_transfer كانت موجودة ومختبَرة،
بس مفيش طريق من الـAPI ولا من الشاشة بيوصلها — فالمستخدم اللي عمل تحويلًا
بالغلط ما كانش يقدر يرجّعه من البرنامج.

الاختبارات هنا على العقد نفسه: 201 بالمستند العكسي، سبب إلزامي، تمرير رسالة
الرفض كما هي (طبقات المصدر غير كافية)، منع العكس مرتين، وصلاحية الترحيل.
"""

import datetime
import itertools
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from core.models import User
from permissions.services import assign_role, seed_default_roles
from retail.costing import consume_stock
from retail.models import Product, StockCostLayer
from retail.tests import make_company
from warehouses.models import Warehouse, WarehouseTransfer, WarehouseTransferLine
from warehouses.services import post_warehouse_transfer

_SEQ = itertools.count(1)


class WarehouseTransferReverseApiTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.wh_a = Warehouse.objects.create(
            company=self.company, branch=self.branch, code="RVA", name="المصدر", is_default=True
        )
        self.wh_b = Warehouse.objects.create(company=self.company, branch=self.branch, code="RVB", name="الوجهة")
        self.product = Product.objects.create(
            company=self.company,
            name="صنف العكس",
            sku=f"RV-API-{next(_SEQ)}",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
            cost_method="FIFO",
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.url = "/api/warehouses/transfers/"

    def _posted_transfer(self, qty="4", receive_qty="4"):
        from retail.costing import receive_stock

        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal(receive_qty),
            unit_cost=Decimal("50"),
            source_type="test",
            source_id=f"recv-{next(_SEQ)}",
            warehouse=self.wh_a,
        )
        transfer = WarehouseTransfer.objects.create(
            company=self.company,
            branch=self.branch,
            number="",
            from_warehouse=self.wh_a,
            to_warehouse=self.wh_b,
            transfer_date=datetime.date.today(),
        )
        WarehouseTransferLine.objects.create(transfer=transfer, product=self.product, quantity=Decimal(qty))
        return post_warehouse_transfer(transfer, created_by=self.user)

    def test_reverse_endpoint_posts_reversal_document(self):
        transfer = self._posted_transfer()
        response = self.client.post(
            f"{self.url}{transfer.pk}/reverse/",
            {"reason": "خطأ في إدخال التحويل"},
            format="json",
        )
        self.assertEqual(response.status_code, 201, response.content)
        data = response.json()
        self.assertEqual(data["reverses"], transfer.pk)
        self.assertEqual(data["from_warehouse"], self.wh_b.pk)
        self.assertEqual(data["to_warehouse"], self.wh_a.pk)
        self.assertEqual(data["status"], "POSTED")
        self.assertEqual(Decimal(data["lines"][0]["unit_cost"]), Decimal("50.0000"))

        # المستند الأصلي يظهر معكوسًا في القائمة بعد العكس.
        listed = self.client.get(f"{self.url}?company={self.company.pk}").json()
        rows = listed["results"] if isinstance(listed, dict) else listed
        original = next(row for row in rows if row["id"] == transfer.pk)
        self.assertTrue(original["is_reversed"])
        self.assertEqual(original["reversal_number"], data["number"])

    def test_reverse_without_reason_is_rejected_with_the_service_message(self):
        transfer = self._posted_transfer()
        response = self.client.post(f"{self.url}{transfer.pk}/reverse/", {}, format="json")
        self.assertEqual(response.status_code, 400)
        self.assertIn("سبب", response.json()["detail"])

    def test_reverse_after_partial_issue_returns_the_specific_reason(self):
        """صرف جزء من الكمية في الوجهة: رسالة الرفض تصل بنصها لا برسالة عامة."""
        transfer = self._posted_transfer(qty="4")
        consume_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("1"),
            kind="SALES_INVOICE",
            source_type="test",
            source_id="dest-issue",
            warehouse=self.wh_b,
        )
        response = self.client.post(
            f"{self.url}{transfer.pk}/reverse/",
            {"reason": "إلغاء التحويل"},
            format="json",
        )
        self.assertEqual(response.status_code, 400, response.content)
        detail = response.json()["detail"]
        self.assertIn("غير كافية للعكس", detail)
        self.assertIn("مخزن الوجهة", detail)
        # الرفض ما عملش مستندًا عكسيًا ولا حرّك الكمية.
        self.assertFalse(WarehouseTransfer.objects.filter(reverses=transfer).exists())
        layer = StockCostLayer.objects.get(
            company=self.company, branch=self.branch, warehouse=self.wh_b, product=self.product
        )
        self.assertEqual(layer.quantity, Decimal("3"))

    def test_reversing_twice_is_rejected(self):
        transfer = self._posted_transfer()
        first = self.client.post(f"{self.url}{transfer.pk}/reverse/", {"reason": "خطأ"}, format="json")
        self.assertEqual(first.status_code, 201, first.content)
        second = self.client.post(f"{self.url}{transfer.pk}/reverse/", {"reason": "تاني"}, format="json")
        self.assertEqual(second.status_code, 400)
        self.assertIn("معكوس", second.json()["detail"])

    def test_reverse_requires_the_post_permission(self):
        transfer = self._posted_transfer()
        roles = seed_default_roles(self.company)
        viewer = User.objects.create_user(
            username="viewer-rev",
            password="pass1234",
            role=User.Role.ACCOUNTANT,
            company=self.company,
            branch=self.branch,
        )
        assign_role(viewer, roles["viewer"], self.company, self.branch)
        client = APIClient()
        client.force_authenticate(user=viewer)
        response = client.post(f"{self.url}{transfer.pk}/reverse/", {"reason": "محاولة"}, format="json")
        self.assertEqual(response.status_code, 403, response.content)
        self.assertFalse(WarehouseTransfer.objects.filter(reverses=transfer).exists())
