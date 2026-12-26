"""اختبارات البحث العام (Ctrl+K) — /api/core/global-search/.

التركيز على ثلاثة أشياء تُفسد الميزة عمليًا: نتيجة من نوع لا يملك
المستخدم صلاحيته، نتيجة من فرع آخر، وبطء يفقد الغرض (الكتابة أثناء
العمل). لذلك كل نوع يُختبر بنتيجته، والصلاحية والفرع بنفي صريح،
والأداء بقياس فعلي على ٥٠٠٠ صنف و٢٠٠٠ عميل.
"""

import datetime
import time
from decimal import Decimal

from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient

from core.models import Branch, User
from modules.services import activate_activity
from modules.tests import make_company
from partners.models import Customer, Supplier
from permissions.models import Permission, Role, RolePermission, UserRole
from purchasing.models import PurchaseInvoice
from retail.models import Product, SalesInvoice


class GlobalSearchTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.user = make_company()
        # وحدة المبيعات مفعّلة: بلا تفعيلها تُغلق retail:view فتُخفى نتائجها.
        activate_activity(cls.company, "retail")
        cls.branch = cls.company.branches.filter(is_main=True).first()
        cls.other_branch = Branch.objects.create(company=cls.company, name="فرع ثانٍ", is_main=False)
        cls.client_api = APIClient()
        cls.client_api.force_authenticate(user=cls.user)

        cls.customer = Customer.objects.create(company=cls.company, name="شركة النور للتجارة", phone="01001234567")
        cls.supplier = Supplier.objects.create(company=cls.company, name="مورد الأسمنت")
        cls.product = Product.objects.create(
            company=cls.company,
            name="أسمنت بورتلاندي",
            sku="CEM-500",
            barcode="622100214",
            sale_price=Decimal("150"),
            purchase_price=Decimal("120"),
        )
        cls.invoice = SalesInvoice.objects.create(
            company=cls.company,
            branch=cls.branch,
            customer=cls.customer,
            number="INV-9001",
            invoice_date=datetime.date(2026, 12, 20),
            status=SalesInvoice.Status.DRAFT,
        )
        cls.other_invoice = SalesInvoice.objects.create(
            company=cls.company,
            branch=cls.other_branch,
            customer=cls.customer,
            number="INV-7777",
            invoice_date=datetime.date(2026, 12, 20),
            status=SalesInvoice.Status.DRAFT,
        )
        cls.purchase = PurchaseInvoice.objects.create(
            company=cls.company,
            branch=cls.branch,
            supplier=cls.supplier,
            number="PI-5001",
            invoice_date=datetime.date(2026, 12, 20),
            status=PurchaseInvoice.Status.DRAFT,
        )

    def search(self, query, client=None):
        response = (client or self.client_api).get(f"/api/core/global-search/?company={self.company.pk}&q={query}")
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()

    def keys(self, payload):
        return {group["key"] for group in payload["groups"]}

    def test_finds_customer_by_name_and_phone(self):
        payload = self.search("النور")
        self.assertIn("customers", self.keys(payload))
        titles = [item["title"] for g in payload["groups"] for item in g["items"]]
        self.assertIn("شركة النور للتجارة", titles)
        phone = self.search("01001234567")
        self.assertIn("customers", self.keys(phone))

    def test_finds_product_by_barcode_and_sku(self):
        for query in ("622100214", "CEM-500", "أسمنت"):
            payload = self.search(query)
            self.assertIn("products", self.keys(payload), query)
            products = next(g for g in payload["groups"] if g["key"] == "products")
            item = products["items"][0]
            self.assertEqual(item["kind"], "product")
            self.assertEqual(item["id"], self.product.pk)

    def test_finds_invoices_and_purchase_invoice_by_number(self):
        sale = self.search("INV-9001")
        self.assertIn("sales_invoices", self.keys(sale))
        ids = [i["id"] for g in sale["groups"] if g["key"] == "sales_invoices" for i in g["items"]]
        self.assertIn(self.invoice.pk, ids)
        buy = self.search("PI-5001")
        self.assertIn("purchase_invoices", self.keys(buy))

    def test_other_branch_invoice_is_not_returned(self):
        """الفرع النشط يحدّ النتائج: رقم فرع آخر لا يظهر ولا يُكشف وجوده."""
        payload = self.search("INV-7777")
        self.assertNotIn("sales_invoices", self.keys(payload))

    def test_groups_hidden_without_module_permission(self):
        """مستخدم بلا صلاحية retail لا يرى الأصناف ولا الفواتير — ولا يعرف بوجودها."""
        role = Role.objects.create(company=self.company, code="partners_only", name_ar="شركاء فقط")
        RolePermission.objects.create(
            role=role,
            permission=Permission.objects.get(module__code="partners", action="view"),
        )
        user = User.objects.create_user(
            username="partners-only", password="pass1234", company=self.company, branch=self.branch
        )
        UserRole.objects.create(user=user, role=role, company=self.company, branch=self.branch)
        client = APIClient()
        client.force_authenticate(user=user)
        payload = self.search("أسمنت", client=client)
        self.assertNotIn("products", self.keys(payload))
        payload = self.search("النور", client=client)
        self.assertIn("customers", self.keys(payload))

    def test_short_query_returns_nothing(self):
        self.assertEqual(self.search("ا")["groups"], [])

    def test_performance_on_large_catalog(self):
        """٥٠٠٠ صنف و٢٠٠٠ عميل: تحت ١٫٥ ثانية وأقل من ١٦ استعلامًا.

        العميل يكتب على كل حرفين، فالبحث الذي يستهلك ثواني يجعل الشاشة
        تتجمّد؛ والاستعلامات الكثيرة تُشبع الخادم مع كل مستخدم.

        الحد الزمني فضفاض بقصد — ماكينات CI المشتركة بتتقلب (تست كان حده
        ٠٫٣ ثانية وفشل عند ٠٫٣٠١ على رانر مشغول). التست هدفه يمسك تراجعًا
        بمقياس كبير (استعلام بيرجع N+1 أو full scan) مش يعدّي ١٫٥ ثانية؛
        والحارس الحقيقي على التراجع هو ثبات عدد الاستعلامات تحت.
        """
        Product.objects.bulk_create(
            [
                Product(
                    company=self.company,
                    name=f"صنف اختبار {i}",
                    sku=f"SKU-{i:05d}",
                    barcode=f"BAR-{i:05d}",
                    sale_price=Decimal("10"),
                    purchase_price=Decimal("8"),
                )
                for i in range(5000)
            ]
        )
        Customer.objects.bulk_create([Customer(company=self.company, name=f"عميل اختبار {i}") for i in range(2000)])
        with CaptureQueriesContext(connection) as many:
            started = time.perf_counter()
            payload = self.search("اختبار 4999")
            elapsed = time.perf_counter() - started
        self.assertTrue(payload["groups"])
        self.assertLess(elapsed, 1.5, f"البحث استغرق {elapsed:.3f} ثانية")
        # عدد الاستعلامات ثابت لا يكبر بعدد النتائج: لا استعلام لكل صف.
        # (الثابت = استعلامات الصلاحيات/الفرع مرة واحدة + استعلام لكل نوع.)
        with CaptureQueriesContext(connection) as few:
            self.search("اختبار 4999 رقم لا يطابق شيئًا")
        self.assertEqual(len(many), len(few))
        self.assertLessEqual(len(many), 16, f"{len(many)} استعلامًا للبحث الواحد")
