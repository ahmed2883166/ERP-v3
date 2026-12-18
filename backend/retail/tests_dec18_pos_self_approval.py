"""اعتماد ذاتي مقنّع في نقطة البيع: خصم فوق حد الشركة يتوقف للاعتماد.

كاشير يملك retail:approve كان يخصم 9,000 من 10,000 ويرحّل الفاتورة فورًا
بيده — اعتماد ذاتي مقنّع بصلاحية. القاعدة القائمة (إعداد الشركة
prevent_self_approval، مفعّل افتراضيًا): الفاتورة تتوقف «بانتظار
الاعتماد» حتى يعتمدها مستخدم آخر، ومنشئها لا يعتمدها. والشركة التي
تغلق الإعداد (محاسب واحد) تبقى على المسار المبسّط: تُرحَّل فورًا.
"""

from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account
from core.models import User
from permissions.services import assign_role, seed_default_roles
from retail.models import PosSession, Product, SalesInvoice, Stock
from retail.services import approve_sales_invoice, post_sales_invoice
from retail.tests import make_approver, make_company
from treasury.models import TreasuryAccount


class PosDiscountSelfApprovalTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.admin = make_company()
        roles = seed_default_roles(cls.company)
        cls.cashier = User.objects.create_user(
            username="cashier-approver", password="x", role=User.Role.SALES, company=cls.company, branch=cls.branch
        )
        assign_role(cls.cashier, roles["sales"], cls.company, cls.branch)
        assign_role(cls.cashier, roles["accountant"], cls.company, cls.branch)
        cls.other_approver = make_approver(cls.company, cls.branch)
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف نقطة بيع",
            sku="POS-SA-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        cls.cash = TreasuryAccount.objects.create(
            company=cls.company,
            branch=cls.branch,
            name="صندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(cls.company, "1000"),
        )
        PosSession.objects.create(company=cls.company, branch=cls.branch, treasury_account=cls.cash)
        Stock.objects.create(company=cls.company, branch=cls.branch, product=cls.product, quantity=Decimal("50"))
        cls.cashier.refresh_from_db()

    def setUp(self):
        self.client = APIClient()

    def _sale(self, discount="90"):
        self.client.force_authenticate(user=self.cashier)
        return self.client.post(
            "/api/retail/pos-sale/",
            {
                "branch": self.branch.pk,
                "payment_method": "CASH",
                "treasury_account": self.cash.pk,
                "items": [{"product": self.product.pk, "quantity": "1", "discount_amount": discount}],
            },
            format="json",
        )

    def test_discount_above_limit_waits_for_another_approver(self):
        resp = self._sale()
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice = SalesInvoice.objects.get(pk=resp.data["id"])
        # 90% خصم بحد 10%: تتوقف بانتظار اعتماد مستخدم آخر، ولا تُرحَّل.
        self.assertEqual(invoice.status, SalesInvoice.Status.PENDING_APPROVAL)
        self.assertIsNone(invoice.journal_entry_id)
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("0"))

    def test_creator_cannot_approve_own_pos_invoice(self):
        resp = self._sale()
        invoice = SalesInvoice.objects.get(pk=resp.data["id"])
        with self.assertRaises(ValueError):
            approve_sales_invoice(invoice, user=self.cashier)

    def test_other_approver_can_approve_then_post(self):
        resp = self._sale()
        invoice = SalesInvoice.objects.get(pk=resp.data["id"])
        approved = approve_sales_invoice(invoice, user=self.other_approver)
        self.assertEqual(approved.status, SalesInvoice.Status.APPROVED)
        posted = post_sales_invoice(approved, created_by=self.other_approver, pos=True)
        self.assertEqual(posted.status, SalesInvoice.Status.POSTED)

    def test_company_without_self_approval_prevention_posts_directly(self):
        self.company.prevent_self_approval = False
        self.company.save(update_fields=["prevent_self_approval"])
        resp = self._sale()
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice = SalesInvoice.objects.get(pk=resp.data["id"])
        self.assertEqual(invoice.status, SalesInvoice.Status.POSTED)

    def test_discount_within_limit_posts_directly(self):
        resp = self._sale(discount="5")
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice = SalesInvoice.objects.get(pk=resp.data["id"])
        self.assertEqual(invoice.status, SalesInvoice.Status.POSTED)
