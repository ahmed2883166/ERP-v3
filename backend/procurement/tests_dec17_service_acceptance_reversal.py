"""مراجعة 2026-12-17 — بند ٧: بوابة استلام الخدمة ومسار عكسها.

١) عكس استلام خدمة معتمد **بعد فوترة بنوده** كان مسموحًا: البوابة تُفحص
   عند الترحيل فقط، فيبقى مفوتر مرحّل بلا استلام يغطيه.
٢) بند فاتورة بلا ربط ببند أمر الشراء كان يتخطى البوابة (المقارنة تمرّ
   على البنود المربوطة فقط) — الربط صار إجباريًا على أمر خدمة له استلام.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import activate_activity, activate_core_modules
from partners.services import create_supplier_with_opening
from permissions.services import assign_role, seed_default_roles
from procurement.models import PurchaseServiceAcceptance
from procurement.services import accept_service_acceptance, cancel_service_acceptance
from purchasing.models import PurchaseInvoice, PurchaseOrder
from purchasing.services import post_purchase_invoice
from retail.models import Product


def make_company():
    company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
    # عبور رأس السنة: فتح فترات السنة السابقة والقادمة (إعداد اختبارات فقط).
    from core.test_support import open_rollover_periods

    open_rollover_periods(company)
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


class ServiceAcceptanceReversalTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.supplier = create_supplier_with_opening(company=self.company, name="مورّد", opening_balance=0)
        self.product = Product.objects.create(
            company=self.company,
            name="خدمة صيانة",
            sku="S2-7R",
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

    def _acceptance(self, quantity):
        acc = PurchaseServiceAcceptance.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_order=self.order,
            acceptance_date=self.today,
        )
        acc.lines.create(purchase_order_line=self.pol, quantity_accepted=Decimal(quantity))
        return accept_service_acceptance(acc, user=self.user)

    def _invoice(self, quantity, link=True):
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_order=self.order,
            invoice_date=self.today,
        )
        invoice.lines.create(
            product=self.product,
            purchase_order_line=self.pol if link else None,
            quantity=Decimal(quantity),
            unit_cost=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        return invoice

    def test_reversal_refused_when_invoiced(self):
        acc = self._acceptance("5")
        invoice = self._invoice("5")
        post_purchase_invoice(invoice, user=self.user)
        with self.assertRaises(ValueError) as ctx:
            cancel_service_acceptance(acc, user=self.user, reason="خطأ في الكمية")
        self.assertIn("مفوترة", str(ctx.exception))
        acc.refresh_from_db()
        self.assertEqual(acc.status, PurchaseServiceAcceptance.Status.ACCEPTED)

    def test_reversal_allowed_when_remaining_coverage_suffices(self):
        self._acceptance("3")
        extra = self._acceptance("2")
        invoice = self._invoice("3")
        post_purchase_invoice(invoice, user=self.user)
        # الاستلام الثاني (2) غير مفوتر: عكسه يترك 3 معتمدة تغطي 3 مفوترة.
        cancel_service_acceptance(extra, user=self.user, reason="استلام مكرر")
        extra.refresh_from_db()
        self.assertEqual(extra.status, PurchaseServiceAcceptance.Status.CANCELLED)

    def test_unlinked_invoice_line_does_not_bypass_gate(self):
        self._acceptance("5")
        invoice = self._invoice("5", link=False)
        with self.assertRaises(ValueError) as ctx:
            post_purchase_invoice(invoice, user=self.user)
        self.assertIn("ربط", str(ctx.exception))
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, PurchaseInvoice.Status.DRAFT)


class ServiceInvoiceWithoutOrderTests(TestCase):
    """فاتورة خدمة بلا أمر شراء: مسموحة (قرار أحمد ١٧/١٢) لكنها موسومة في التدقيق."""

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.supplier = create_supplier_with_opening(company=self.company, name="مورّد", opening_balance=0)
        self.product = Product.objects.create(
            company=self.company,
            name="خدمة استشارة",
            sku="S2-7N",
            purchase_price=Decimal("100"),
            sale_price=Decimal("150"),
            is_service=True,
        )
        self.today = datetime.date.today()

    def _invoice(self):
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            invoice_date=self.today,
        )
        invoice.lines.create(
            product=self.product,
            quantity=Decimal("2"),
            unit_cost=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        return invoice

    def test_posted_and_flagged_in_audit(self):
        from audit.models import AuditLog

        invoice = self._invoice()
        post_purchase_invoice(invoice, user=self.user)
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, PurchaseInvoice.Status.POSTED)
        entry = AuditLog.objects.filter(
            company=self.company, resource_type="purchase_invoice_without_po", object_id=invoice.pk
        ).first()
        self.assertIsNotNone(entry)
        self.assertEqual(entry.details["flag"], "service_invoice_without_purchase_order")

    def test_goods_invoice_without_order_is_not_flagged(self):
        from audit.models import AuditLog

        goods = Product.objects.create(
            company=self.company,
            name="صنف",
            sku="S2-7G",
            purchase_price=Decimal("100"),
            sale_price=Decimal("150"),
            is_service=False,
        )
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            invoice_date=self.today,
        )
        invoice.lines.create(product=goods, quantity=Decimal("1"), unit_cost=Decimal("100"), tax_rate="0")
        post_purchase_invoice(invoice, user=self.user)
        self.assertFalse(
            AuditLog.objects.filter(company=self.company, resource_type="purchase_invoice_without_po").exists()
        )
