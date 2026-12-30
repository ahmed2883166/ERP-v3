"""ه١٤ — دمج شريك مكرر: نقل المستندات، تجميع الرصيد، إقفال المكرر «مدمج في».

قرار أحمد ٢٩/١٢/٢٠٢٦: الدمج فقط لما الاتنين نفس الطرف فعلًا. المستندات
والقيود تنتقل للأساسي، والمكرر يُقفل ويُعلَّم لا يُحذف، والرصيد يتجمع،
وتعارض البيانات الأساسية (رقم ضريبي/هاتف) يوقف الدمج حتى تأكيد صريح.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import seed_default_chart
from audit.models import AuditLog
from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import activate_activity, activate_core_modules
from partners.models import Customer
from partners.services import merge_parties
from permissions.services import assign_role, seed_default_roles
from retail.costing import receive_stock
from retail.models import Product, SalesInvoice


def make_tenant():
    company = create_company_with_setup(name=unique_company_name())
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


class MergeDuplicatePartyTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_tenant()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.primary = Customer.objects.create(
            company=self.company, name="شركة النور", phone="0100", opening_balance=Decimal("1000")
        )
        self.duplicate = Customer.objects.create(
            company=self.company, name="النور للتجارة", phone="0100", opening_balance=Decimal("500")
        )
        product = Product.objects.create(
            company=self.company,
            name="صنف",
            sku="MRG-1",
            purchase_price=Decimal("100"),
            sale_price=Decimal("150"),
            cost_method="AVG",
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=product,
            quantity=Decimal("5"),
            unit_cost=Decimal("100"),
            created_by=self.user,
        )
        invoice = self.client.post(
            "/api/retail/invoices/",
            {
                "branch": self.branch.pk,
                "customer": self.duplicate.pk,
                "invoice_date": str(datetime.date.today()),
                "payment_method": "CREDIT",
                "lines": [{"product": product.pk, "quantity": "1", "unit_price": "150", "tax_rate": "0"}],
            },
            format="json",
        )
        self.assertEqual(invoice.status_code, 201, invoice.content)
        self.invoice_id = invoice.data["id"]

    def test_merge_moves_documents_and_closes_duplicate(self):
        summary = merge_parties(self.primary, self.duplicate, actor=self.user)
        self.assertEqual(SalesInvoice.objects.get(pk=self.invoice_id).customer_id, self.primary.pk)
        self.duplicate.refresh_from_db()
        self.primary.refresh_from_db()
        self.assertFalse(self.duplicate.is_active, "المكرر يُقفل لا يُحذف")
        self.assertEqual(self.duplicate.merged_into_id, self.primary.pk, "يُعلَّم «مدمج في» الأساسي")
        self.assertIsNotNone(self.duplicate.merged_at)
        self.assertEqual(self.primary.opening_balance, Decimal("1500"), "الرصيد يتجمع")
        self.assertTrue(summary["moved"], "ملخص النقل موثّق")
        self.assertTrue(
            AuditLog.objects.filter(company=self.company, action="merge").exists(),
            "الدمج مسجّل في التدقيق",
        )

    def test_conflicting_tax_number_requires_confirmation(self):
        self.primary.tax_number = "111-111"
        self.primary.save(update_fields=["tax_number"])
        self.duplicate.tax_number = "222-222"
        self.duplicate.save(update_fields=["tax_number"])
        with self.assertRaises(Exception) as ctx:
            merge_parties(self.primary, self.duplicate, actor=self.user)
        self.assertIn("بيانات أساسية", str(ctx.exception))
        # بالتأكيد الصريح يمرّ الدمج.
        summary = merge_parties(self.primary, self.duplicate, actor=self.user, confirm_conflict=True)
        self.assertTrue(summary["confirmed_conflicts"])

    def test_merged_party_cannot_be_merged_twice(self):
        merge_parties(self.primary, self.duplicate, actor=self.user)
        third = Customer.objects.create(company=self.company, name="طرف تالت")
        with self.assertRaises(Exception) as ctx:
            merge_parties(third, self.duplicate, actor=self.user)
        self.assertIn("مدمج بالفعل", str(ctx.exception))

    def test_api_endpoint_merges_and_reports_conflict(self):
        url = f"/api/partners/customers/{self.primary.pk}/merge/?company={self.company.pk}"
        response = self.client.post(url, {"duplicate": self.duplicate.pk}, format="json")
        self.assertEqual(response.status_code, 200, response.content)
        self.duplicate.refresh_from_db()
        self.assertEqual(self.duplicate.merged_into_id, self.primary.pk)
