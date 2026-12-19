"""L-012 (جزء دفتر المخزون) — مخزن شركة أخرى يرد 404 لا 200 فارغًا.

كان دفتر حركة المخزون يقرأ ``Warehouse`` بمعرّفه بلا شرط شركة: مخزن شركة
أخرى يمرّ فيُبنى الدفتر بفلتر لا يطابق شيئًا ويرد 200 بجدول فارغ، ومعرّف
غير موجود يرد 404. الفرق بين الردّين يكشف للمستخدم أي معرّفات مخازن
موجودة عند غيره. الآن الاثنان 404 واحد.
"""

from rest_framework.test import APIClient
from django.test import TestCase

from core.services import create_company_with_setup
from core.testing import unique_company_name
from retail.tests import make_company
from warehouses.models import Warehouse


class StockLedgerWarehouseScopeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.own_warehouse = Warehouse.objects.create(
            company=cls.company,
            branch=cls.branch,
            code="WH-OWN",
            name="مخزن الشركة",
        )
        other_company = create_company_with_setup(name=unique_company_name("شركة أخرى"))
        other_branch = other_company.branches.filter(is_main=True).first()
        cls.foreign_warehouse = Warehouse.objects.create(
            company=other_company,
            branch=other_branch,
            code="WH-FOREIGN",
            name="مخزن شركة أخرى",
        )

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def test_own_warehouse_is_reported(self):
        resp = self.client.get("/api/reports/stock-ledger/", {"warehouse": self.own_warehouse.pk})
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_foreign_warehouse_is_not_found(self):
        resp = self.client.get("/api/reports/stock-ledger/", {"warehouse": self.foreign_warehouse.pk})
        self.assertEqual(resp.status_code, 404, resp.content)

    def test_missing_warehouse_gives_the_same_answer_as_a_foreign_one(self):
        missing = self.client.get("/api/reports/stock-ledger/", {"warehouse": 999999})
        foreign = self.client.get("/api/reports/stock-ledger/", {"warehouse": self.foreign_warehouse.pk})
        self.assertEqual(missing.status_code, foreign.status_code, foreign.content)
        self.assertEqual(missing.json()["detail"], foreign.json()["detail"])
