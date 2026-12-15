"""دفعة 10 — A6: بوابة استلام الخدمة تحسب المفوتر تراكميًا.

أمر خدمة باستلام معتمد 5، ثم فاتورتان كل منهما 5: كانت البوابة تفحص
كمية كل فاتورة وحدها فتمرّ الاثنتان، فيُفوتر 10 على استلام 5.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from modules.services import activate_activity, activate_core_modules
from partners.services import create_supplier_with_opening
from permissions.services import assign_role, seed_default_roles
from procurement.models import PurchaseServiceAcceptance
from procurement.services import accept_service_acceptance
from purchasing.models import PurchaseInvoice, PurchaseOrder
from purchasing.services import post_purchase_invoice
from retail.models import Product


def make_company():
    company = create_company_with_setup(name="شركة استلام الخدمة")
    seed_default_chart(company)
    activate_core_modules(company)
    activate_activity(company, "services")
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    user = User.objects.create_user(
        username="admin", password="pass1234", role=User.Role.ADMIN, company=company, branch=branch
    )
    assign_role(user, roles["admin"], company, branch)
    return company, branch, user


class ServiceAcceptanceCumulativeGateTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.supplier = create_supplier_with_opening(company=self.company, name="مورّد", opening_balance=0)
        self.product = Product.objects.create(
            company=self.company,
            name="خدمة صيانة",
            sku="A6-1",
            purchase_price=Decimal("100"),
            sale_price=Decimal("150"),
            is_service=True,
        )
        self.today = datetime.date.today()
        self.order = PurchaseOrder.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            order_date=self.today,
            status=PurchaseOrder.Status.APPROVED,
        )
        self.pol = self.order.lines.create(product=self.product, quantity=Decimal("10"), unit_cost=Decimal("100"))
        self.acc = PurchaseServiceAcceptance.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_order=self.order,
            acceptance_date=self.today,
        )
        self.acc.lines.create(purchase_order_line=self.pol, quantity_accepted=Decimal("5"))
        accept_service_acceptance(self.acc, user=self.user)

    def _invoice(self, quantity):
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_order=self.order,
            invoice_date=self.today,
        )
        invoice.lines.create(
            product=self.product,
            purchase_order_line=self.pol,
            quantity=Decimal(quantity),
            unit_cost=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        return invoice

    def test_second_invoice_over_accepted_quantity_is_refused(self):
        first = self._invoice("5")
        post_purchase_invoice(first, user=self.user)
        second = self._invoice("5")
        with self.assertRaises(ValueError) as ctx:
            post_purchase_invoice(second, user=self.user)
        self.assertIn("المفوتر كاملًا", str(ctx.exception))
        second.refresh_from_db()
        self.assertEqual(second.status, PurchaseInvoice.Status.DRAFT)
