"""دفعة 16 — مرتجع بيع بلا فاتورة أصل يتطلب صلاحية اعتماد مدير.

مرتجع بلا فاتورة أصل لا مستند يثبت البيع ولا سعرًا ولا كمية مباعة، فهو
باب إخراج مخزون ورد نقدي بلا سند. صلاحية إنشاء/ترحيل المرتجع لا تكفي:
يلزم اعتماد مبيعات (retail:approve) وإلا صار أي كاتب مبيعات قادرًا على
إنشاء مرتجع كامل بلا بيع أصلي.
"""

from decimal import Decimal

from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from core.models import User
from modules.tests import make_company
from permissions.services import assign_role, seed_default_roles
from retail.models import SalesReturn
from retail.services import post_sales_return


class ReturnWithoutInvoicePermissionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.admin = make_company()
        cls.branch = cls.company.branches.filter(is_main=True).first()
        roles = seed_default_roles(cls.company)
        # دور «مشاهد» بلا أي صلاحية ترحيل أو اعتماد مبيعات.
        cls.viewer = User.objects.create_user(
            username="viewer-b16",
            password="pass1234",
            role=User.Role.ACCOUNTANT,
            company=cls.company,
            branch=cls.branch,
        )
        assign_role(cls.viewer, roles["viewer"], cls.company, cls.branch)
        cls.return_doc = SalesReturn.objects.create(
            company=cls.company,
            branch=cls.branch,
            return_date=timezone.localdate(),
            status=SalesReturn.Status.DRAFT,
            subtotal=Decimal("0"),
            discount_total=Decimal("0"),
            tax_total=Decimal("0"),
            total=Decimal("0"),
        )

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.viewer)
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.branch.refresh_from_db()
        self.return_doc.refresh_from_db()
        self.viewer.refresh_from_db()

    def test_return_without_invoice_requires_manager_approval(self):
        with self.assertRaisesMessage(ValueError, "اعتماد مدير"):
            post_sales_return(self.return_doc, created_by=self.viewer, branch=self.branch)

    def test_return_without_invoice_refused_without_user(self):
        with self.assertRaisesMessage(ValueError, "اعتماد مدير"):
            post_sales_return(self.return_doc, created_by=None, branch=self.branch)

    def test_permission_check_happens_before_any_document_effect(self):
        try:
            post_sales_return(self.return_doc, created_by=self.viewer, branch=self.branch)
        except ValueError:
            pass
        self.return_doc.refresh_from_db()
        # المرتجع ما زال مسودة: لا مخزون عاد ولا قيد رُحّل.
        self.assertEqual(self.return_doc.status, SalesReturn.Status.DRAFT)
        self.assertIsNone(self.return_doc.journal_entry_id)
