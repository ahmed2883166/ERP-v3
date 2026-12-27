"""ه١٤ — تنفيذ دمج شريكين: معاينة إجبارية، قيد فرق، إغلاق، وعكس.

الشروط المتستة: رفض بلا بصمة معاينة أو ببصمة قديمة، رفض لو فيه عائق،
رفض لو حساب فروق الدمج مش مربوط (برسالة بتسمّي الحقل)، والنقل بيحفظ
المعرّفات في سجل يسمح بالعكس.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import ChartOfAccount
from accounting.services import seed_default_chart
from audit.models import AuditLog
from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import activate_core_modules
from partners.models import Customer, PartnerMergeLog
from partners.services import (
    create_customer_with_opening,
    partner_merge_execute,
    partner_merge_preview,
    reverse_partner_merge,
)
from permissions.services import assign_role, seed_default_roles
from retail.models import Product, SalesInvoice, SalesInvoiceLine
from retail.services import create_opening_stock, post_sales_invoice


def make_company(username="admin"):
    company = create_company_with_setup(name=unique_company_name())
    seed_default_chart(company)
    activate_core_modules(company)
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first() or company.branches.first()
    user = User.objects.create_user(
        username=username, password="x", role=User.Role.ADMIN, company=company, branch=branch
    )
    assign_role(user, roles["admin"], company, branch)
    return company, branch, user


class PartnerMergeExecuteTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.source = create_customer_with_opening(
            company=self.company, name="عميل مكرر", opening_balance=Decimal("1000")
        )
        self.target = create_customer_with_opening(
            company=self.company, name="العميل الأساسي", opening_balance=Decimal("2000")
        )
        self.product = Product.objects.create(
            company=self.company, name="صنف دمج", sku="MRG-X", purchase_price=Decimal("10"), sale_price=Decimal("20")
        )
        create_opening_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("20"),
            unit_cost=Decimal("10"),
            opening_date=datetime.date(2026, 12, 1),
            created_by=self.user,
        )
        self.difference_account = ChartOfAccount.objects.filter(
            company=self.company, kind=ChartOfAccount.Kind.EXPENSE
        ).first()

    def _invoice(self, customer, status="posted"):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=customer,
            invoice_date=datetime.date(2026, 12, 20),
            number=f"INV-{customer.pk}-{SalesInvoice.objects.count()}",
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice, product=self.product, quantity=Decimal("2"), unit_price=Decimal("100"), tax_rate=0
        )
        if status == "posted":
            post_sales_invoice(invoice, created_by=self.user)
        return invoice

    def _token(self, source=None, target=None):
        preview = partner_merge_preview(source or self.source, target or self.target)
        return preview["preview_token"]

    def test_merge_requires_matching_preview_token(self):
        self._invoice(self.source)
        with self.assertRaisesMessage(ValueError, "المعاينة"):
            partner_merge_execute(source=self.source, target=self.target, preview_token="", created_by=self.user)
        self.assertTrue(Customer.objects.get(pk=self.source.pk).is_active)

    def test_merge_refuses_when_state_changed_after_preview(self):
        token = self._token()
        self._invoice(self.source)  # مستند جديد بعد المعاينة

        with self.assertRaisesMessage(ValueError, "المعاينة"):
            partner_merge_execute(source=self.source, target=self.target, preview_token=token, created_by=self.user)
        self.assertEqual(SalesInvoice.objects.filter(customer=self.source).count(), 1)

    def test_merge_refuses_when_open_documents_exist(self):
        self._invoice(self.source, status="draft")
        preview = partner_merge_preview(self.source, self.target)

        with self.assertRaisesMessage(ValueError, "مرفوض"):
            partner_merge_execute(
                source=self.source,
                target=self.target,
                preview_token=preview["preview_token"],
                created_by=self.user,
            )

    def test_merge_refuses_without_difference_account_naming_the_field(self):
        self.company.partner_merge_difference_account = None
        self.company.save(update_fields=["partner_merge_difference_account"])

        with self.assertRaisesMessage(ValueError, "partner_merge_difference_account"):
            partner_merge_execute(
                source=self.source,
                target=self.target,
                preview_token=self._token(),
                created_by=self.user,
            )

    def test_merge_moves_documents_closes_source_and_logs_audit(self):
        self.company.partner_merge_difference_account = self.difference_account
        self.company.save(update_fields=["partner_merge_difference_account"])
        first = self._invoice(self.source)
        second = self._invoice(self.source)

        log = partner_merge_execute(
            source=self.source,
            target=self.target,
            preview_token=self._token(),
            reason="عميل مكرر",
            created_by=self.user,
        )

        first.refresh_from_db()
        second.refresh_from_db()
        self.assertEqual((first.customer_id, second.customer_id), (self.target.pk, self.target.pk))
        source = Customer.objects.get(pk=self.source.pk)
        self.assertFalse(source.is_active)
        self.assertEqual(source.merged_into_id, self.target.pk)
        self.assertEqual(source.merged_reason, "عميل مكرر")
        self.assertEqual(log.balance_before, Decimal("1400.00"))
        self.assertEqual(log.variance_amount, Decimal("0"))
        self.assertEqual(Customer.objects.get(pk=self.target.pk).opening_balance, Decimal("3000.00"))
        self.assertEqual(Customer.objects.get(pk=self.source.pk).opening_balance, Decimal("0"))
        moved = {(row["model"], row["field"]): row for row in log.moved}
        self.assertEqual(moved[("retail.SalesInvoice", "customer")]["ids"].count(first.pk), 1)
        self.assertTrue(
            AuditLog.objects.filter(company=self.company, action="merge", resource_type="partner_merge").exists()
        )

    def test_reverse_merge_restores_documents_and_reopens_source(self):
        self.company.partner_merge_difference_account = self.difference_account
        self.company.save(update_fields=["partner_merge_difference_account"])
        invoice = self._invoice(self.source)
        log = partner_merge_execute(
            source=self.source,
            target=self.target,
            preview_token=self._token(),
            created_by=self.user,
        )

        reverse_partner_merge(log, created_by=self.user, reason="غلطة")

        invoice.refresh_from_db()
        self.assertEqual(invoice.customer_id, self.source.pk)
        source = Customer.objects.get(pk=self.source.pk)
        self.assertTrue(source.is_active)
        self.assertIsNone(source.merged_into_id)
        # الرصيد الافتتاحي رجع للمصدر واتخصم من الهدف.
        self.assertEqual(source.opening_balance, Decimal("1000.00"))
        self.assertEqual(Customer.objects.get(pk=self.target.pk).opening_balance, Decimal("2000.00"))
        log.refresh_from_db()
        self.assertIsNotNone(log.reversed_at)
        with self.assertRaisesMessage(ValueError, "اتعكس"):
            reverse_partner_merge(log, created_by=self.user)

    def test_api_merge_endpoint_and_foreign_company_refusal(self):
        self.company.partner_merge_difference_account = self.difference_account
        self.company.save(update_fields=["partner_merge_difference_account"])
        self._invoice(self.source)
        other_company, _b, _u = make_company(username="admin-other")
        foreign = create_customer_with_opening(company=other_company, name="عميل شركة تانية", opening_balance=0)

        stale = self.client.post(
            f"/api/partners/customers/{self.source.pk}/merge/",
            {"into": self.target.pk, "preview_token": "deadbeef"},
            format="json",
        )
        self.assertEqual(stale.status_code, 400, stale.data)

        wrong = self.client.post(
            f"/api/partners/customers/{self.source.pk}/merge/",
            {"into": foreign.pk, "preview_token": self._token()},
            format="json",
        )
        self.assertEqual(wrong.status_code, 404, wrong.data)

        ok = self.client.post(
            f"/api/partners/customers/{self.source.pk}/merge/",
            {"into": self.target.pk, "preview_token": self._token(), "reason": "تكرار"},
            format="json",
        )
        self.assertEqual(ok.status_code, 200, ok.data)
        self.assertTrue(PartnerMergeLog.objects.filter(pk=ok.data["merge_id"]).exists())

    def test_supplier_endpoints_live_on_the_supplier_viewset(self):
        """فعلا المورّد لازم يكونوا على SupplierViewSet مش على جهات الاتصال."""
        from partners.views import CustomerViewSet, PartnerContactViewSet, SupplierViewSet

        self.assertIn("merge", SupplierViewSet.permission_map)
        self.assertIn("merge_preview", SupplierViewSet.permission_map)
        self.assertNotIn("merge", PartnerContactViewSet.permission_map)
        self.assertNotIn("merge_preview", PartnerContactViewSet.permission_map)
        self.assertEqual(CustomerViewSet.permission_map["merge"], ("partners", "edit"))
