"""دفعة 10 — A11: المرتجع يرث خصم مستند الفاتورة، ونسبة الرد التراكمية
على الأساس الصافي نفسه للمرتجع السابق والحالي.

فاتورة 2 × 1000 بخصم مستند 200: صافي البند 1800 (900 للوحدة). مرتجع
وحدة بسعر البند 1000 كان يرد 1000 بدل 900 — أكثر مما دفعه العميل.
ومرتجعان متتاليان على فاتورة عليها إضافة مرتبطة بالعميل كانا يحسبان
المرتجع السابق بقيمته قبل الخصم فتخرج النسبة التراكمية أكبر من الحقيقة.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account, seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from modules.services import activate_activity, activate_core_modules
from partners.services import create_customer_with_opening
from permissions.services import assign_role, seed_default_roles
from retail.costing import receive_stock
from retail.models import Product, SalesInvoice, SalesInvoiceAdjustmentItem, SalesReturn
from retail.services import post_sales_return
from treasury.models import TreasuryAccount, TreasuryTransaction
from treasury.services import post_treasury_transaction


def make_company():
    company = create_company_with_setup(name="شركة خصم مستند الفاتورة")
    # عبور رأس السنة: فتح فترات السنة السابقة والقادمة (إعداد اختبارات فقط).
    from core.test_support import open_rollover_periods

    open_rollover_periods(company)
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


class ReturnInheritsInvoiceDiscountTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=Decimal("0"))
        self.product = Product.objects.create(
            company=self.company,
            name="صنف",
            sku="A11D-1",
            purchase_price=Decimal("400"),
            sale_price=Decimal("1000"),
            cost_method="AVG",
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("400"),
            created_by=self.user,
        )
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
        )
        post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=Decimal("5000"),
            transaction_date=datetime.date(2026, 1, 2),
            description="تمويل",
            created_by=self.user,
        )
        self.today = datetime.date.today()
        resp = self.client.post(
            "/api/retail/invoices/",
            {
                "branch": self.branch.pk,
                "customer": self.customer.pk,
                "invoice_date": str(self.today),
                "payment_method": "CREDIT",
                "discount_total": "200",
                "lines": [{"product": self.product.pk, "quantity": "2", "unit_price": "1000", "tax_rate": "0"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self.client.post(f"/api/retail/invoices/{resp.data['id']}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.invoice = SalesInvoice.objects.get(pk=resp.data["id"])
        self.assertEqual(self.invoice.total, Decimal("1800.00"))

    def test_return_inherits_document_discount_share(self):
        ret = SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            sales_invoice=self.invoice,
            return_date=self.today,
        )
        ret.lines.create(
            product=self.product,
            invoice_line=self.invoice.lines.first(),
            quantity=Decimal("1"),
            unit_price=Decimal("1000"),
            tax_rate=Decimal("0"),
        )
        post_sales_return(ret, created_by=self.user)
        ret.refresh_from_db()
        # 1800 ÷ 2 = 900 للوحدة، لا 1000.
        self.assertEqual(ret.total, Decimal("900.00"))
        self.assertEqual(ret.lines.get().discount_amount, Decimal("100.00"))


class SequentialReturnsUseDiscountedBaseTests(TestCase):
    """منتجات 1000، خصم فاتورة 200 (صافي 800)، إضافة مرتبطة 100 + ضريبة 14%.

    مرتجع أول نصف المنتجات = 400 بعد الخصم → يعكس 50 من الإضافة (50%).
    المرتجع الثاني (الباقي) يعكس 50 الأخرى فقط، فلا يزيد المجموع على 100.
    """

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=Decimal("0"))
        self.product = Product.objects.create(
            company=self.company,
            name="صنف",
            sku="A11D-SEQ",
            purchase_price=Decimal("200"),
            sale_price=Decimal("500"),
            cost_method="AVG",
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("200"),
            created_by=self.user,
        )
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
        )
        post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=Decimal("5000"),
            transaction_date=datetime.date(2026, 1, 2),
            description="تمويل",
            created_by=self.user,
        )
        self.addition = SalesInvoiceAdjustmentItem.objects.create(
            company=self.company,
            customer=self.customer,
            name="إضافة مرتبطة",
            kind="ADDITION",
            calc_type="FIXED",
            value=Decimal("100"),
            account=get_account(self.company, "4200"),
            tax_rate=Decimal("14"),
            apply_by_default=True,
        )
        self.today = datetime.date.today()
        resp = self.client.post(
            "/api/retail/invoices/",
            {
                "branch": self.branch.pk,
                "customer": self.customer.pk,
                "invoice_date": str(self.today),
                "payment_method": "CREDIT",
                "discount_total": "200",
                "lines": [{"product": self.product.pk, "quantity": "2", "unit_price": "500", "tax_rate": "0"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(Decimal(resp.data["total"]), Decimal("914.00"))  # 800 + 100 + 14
        resp = self.client.post(f"/api/retail/invoices/{resp.data['id']}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.invoice = SalesInvoice.objects.get(pk=resp.data["id"])

    def _return(self, quantity="1"):
        resp = self.client.post(
            "/api/retail/returns/",
            {
                "branch": self.branch.pk,
                "customer": self.customer.pk,
                "sales_invoice": self.invoice.pk,
                "return_date": str(self.today),
                "lines": [
                    {
                        "product": self.product.pk,
                        "invoice_line": self.invoice.lines.get().pk,
                        "quantity": quantity,
                        "unit_price": "500",
                        "tax_rate": "0",
                    }
                ],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp

    def _post_return(self, return_id):
        resp = self.client.post(f"/api/retail/returns/{return_id}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp

    def test_two_sequential_returns_reverse_the_addition_on_the_net_base(self):
        first = self._return()
        # صافي البند 400 بعد حصته من خصم المستند 100.
        self.assertEqual(Decimal(first.data["subtotal"]), Decimal("450.00"))
        self.assertEqual(Decimal(first.data["adjustments_total"]), Decimal("50.00"))
        self.assertEqual(Decimal(first.data["adjustments_tax_total"]), Decimal("7.00"))
        self._post_return(first.data["id"])
        second = self._return()
        self.assertEqual(Decimal(second.data["subtotal"]), Decimal("450.00"))
        self.assertEqual(Decimal(second.data["adjustments_total"]), Decimal("50.00"))
        self.assertEqual(Decimal(second.data["adjustments_tax_total"]), Decimal("7.00"))
        self._post_return(second.data["id"])
        # المجموع 100 إضافة و14 ضريبة لا أكثر، والفاتورة كاملة مردودة.
        returns = SalesReturn.objects.filter(sales_invoice=self.invoice, status=SalesReturn.Status.POSTED)
        self.assertEqual(sum((row.adjustments_total for row in returns), Decimal("0")), Decimal("100.00"))
        self.assertEqual(sum((row.adjustments_tax_total for row in returns), Decimal("0")), Decimal("14.00"))
        third = self._return()
        # الكمية كلها مردودة: المسودة تُقبل، والترحيل يُرفض بخطأ الكمية.
        resp = self.client.post(f"/api/retail/returns/{third.data['id']}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_legacy_prior_return_without_inheritance_does_not_over_reverse(self):
        first = self._return()
        self._post_return(first.data["id"])
        # محاكاة مرتجع قديم رُحّل قبل الإصلاح: بلا خصم موروث وبسعر البند كاملًا.
        legacy_line = SalesReturn.objects.get(pk=first.data["id"]).lines.get()
        legacy_line.discount_amount = Decimal("0")
        legacy_line.save(update_fields=["discount_amount", "line_total"])
        second = self._return()
        # الباقي من الإضافة 50 فقط، لا أكثر رغم أن المرتجع السابق رُدّ كاملًا.
        self.assertEqual(Decimal(second.data["adjustments_total"]), Decimal("50.00"))
        self._post_return(second.data["id"])
