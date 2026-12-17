"""fixes24 G2: حقول صامتة/مجهولة + 3 مسلسلات 500."""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from assets.serializers import AssetDepreciationSerializer
from core.tests_branch_scoping import make_company
from partners.models import Supplier
from purchasing.models import SupplierQuote, SupplierRFQ, SupplierRFQLine
from retail.models import Product


class Fixes24g2Tests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف",
            sku="A1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        cls.supplier = Supplier.objects.create(company=cls.company, name="مورد")

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.product.refresh_from_db()

    def test_unknown_field_refused(self):
        r = self.client.post("/api/core/branches/", {"name": "فرع", "bogus_field": 1}, format="json")
        self.assertEqual(r.status_code, 400)
        self.assertIn("bogus_field", r.data)

    def test_confirmation_meta_fields_accepted(self):
        r = self.client.post(
            "/api/core/branches/",
            {"name": "فرع مؤكد", "confirm_negative_treasury": True, "confirm_budget_overrun": True},
            format="json",
        )
        self.assertEqual(r.status_code, 201, r.data)

    def test_read_only_field_refused_not_silently_replaced(self):
        r = self.client.post("/api/core/branches/", {"name": "فرع", "company": 99999}, format="json")
        self.assertEqual(r.status_code, 400)
        self.assertIn("company", r.data)

    def test_rfq_create_and_nested_unknown_refused(self):
        payload = {
            "branch": self.branch.pk,
            "rfq_date": str(datetime.date.today()),
            "lines": [{"product": self.product.pk, "quantity": "10"}],
        }
        r = self.client.post("/api/purchasing/rfqs/", payload, format="json")
        self.assertEqual(r.status_code, 201, r.data)
        payload["lines"] = [{"product": self.product.pk, "quantity": "10", "notes": "x"}]
        r = self.client.post("/api/purchasing/rfqs/", payload, format="json")
        self.assertEqual(r.status_code, 400)

    def test_quotes_list_and_create(self):
        rfq = SupplierRFQ.objects.create(
            company=self.company,
            branch=self.branch,
            number="RFQ-1",
            rfq_date=datetime.date.today(),
        )
        line = SupplierRFQLine.objects.create(rfq=rfq, product=self.product, quantity=Decimal("10"))
        r = self.client.get("/api/purchasing/quotes/")
        self.assertEqual(r.status_code, 200, r.data)
        r = self.client.post(
            "/api/purchasing/quotes/",
            {
                "rfq": rfq.pk,
                "supplier": self.supplier.pk,
                "lines": [{"rfq_line": line.pk, "unit_price": "40"}],
            },
            format="json",
        )
        self.assertEqual(r.status_code, 201, r.data)
        self.assertEqual(SupplierQuote.objects.count(), 1)

    def test_depreciation_serializer_fields_valid(self):
        self.assertNotIn("reversal_journal", AssetDepreciationSerializer().fields)
        r = self.client.get("/api/assets/depreciations/")
        self.assertEqual(r.status_code, 200, r.data)
