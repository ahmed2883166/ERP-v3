"""بند الشراء ١ (متوسط) — أعمار الموردين تُظهر فائضًا وهميًا بعد استرداد مرتجع مسدد.

تقرير المراجعة العميقة 2026-12-26 (موديول الشراء، بند ١): فاتورة 200 سُددت
نقدًا بالكامل، ثم مرتجع كلي 200، ثم استرداد نقدي 200 مرحّل. المستحق الفرعي
صفر والدفتر 2000 صفر، لكن أعمار الموردين تعرض «مقدمات/فائض سداد 200»
وصافي −200.

السبب: `purchase_invoice_payment_map` يحسب الفائض = التخصيص الصريح −
(إجمالي الفاتورة − المرتجعات) ولا يخصم الاستردادات المرحّلة المرتبطة
بالمرتجع، بينما `supplier_outstanding` يخصمها فيطابق الدفتر. `ap_aging`
تجمع هذا الفائض في `advances` وتخصمه من الصافي.

هذا الملف يثبت الحالة على main: بعد الاسترداد لا فائض ولا صافي سالب.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import JournalLine
from accounting.services import EFFECTIVE_STATUSES, get_account, seed_default_chart
from core.models import User
from core.services import create_company_with_setup, create_fiscal_year
from core.testing import unique_company_name
from modules.services import activate_activity, activate_core_modules
from partners.services import create_supplier_with_opening
from permissions.services import assign_role, seed_default_roles
from procurement.models import SupplierRefund
from procurement.services import post_supplier_refund
from purchasing.models import PurchaseInvoice, PurchaseReturn
from purchasing.services import supplier_outstanding
from reports.services import ap_aging
from retail.models import Product
from treasury.models import TreasuryAccount
from treasury.services import post_treasury_transaction


def make_company():
    company = create_company_with_setup(name=unique_company_name())
    # عبور رأس السنة: فتح فترات السنة السابقة والقادمة (إعداد اختبارات فقط).
    from core.test_support import open_rollover_periods

    open_rollover_periods(company)
    seed_default_chart(company)
    activate_core_modules(company)
    activate_activity(company, "retail")
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    user = User.objects.create_user(
        username="admin", password="<redacted>", role=User.Role.ADMIN, company=company, branch=branch
    )
    assign_role(user, roles["admin"], company, branch)
    return company, branch, user


class SupplierAgingAfterRefundTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.today = datetime.date(2026, 12, 1)
        create_fiscal_year(cls.company, 2026)
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد بند الشراء ١", opening_balance=0)
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف بند الشراء ١",
            sku="SUP-B1",
            purchase_price=Decimal("100"),
            sale_price=Decimal("150"),
            tax_rate=Decimal("0"),
        )
        cls.cash = TreasuryAccount.objects.create(
            company=cls.company,
            name="صندوق بند الشراء ١",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(cls.company, "1000"),
        )

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind="RECEIPT",
            amount=Decimal("100000"),
            transaction_date=datetime.date(2026, 1, 2),
            description="تمويل الصندوق",
            created_by=self.user,
        )

    def _balance(self, code):
        from django.db.models import Sum

        account = get_account(self.company, code)
        agg = JournalLine.objects.filter(account=account, entry__status__in=EFFECTIVE_STATUSES).aggregate(
            debit=Sum("debit"), credit=Sum("credit")
        )
        return (agg["debit"] or Decimal("0")) - (agg["credit"] or Decimal("0"))

    def _posted_invoice(self, amount="200"):
        body = {
            "branch": self.branch.pk,
            "supplier": self.supplier.pk,
            "invoice_date": str(self.today),
            "lines": [{"product": self.product.pk, "quantity": "2", "unit_cost": "100", "tax_rate": "0"}],
        }
        resp = self.client.post("/api/purchasing/invoices/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice_id = resp.data["id"]
        resp = self.client.post(f"/api/purchasing/invoices/{invoice_id}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        return PurchaseInvoice.objects.get(pk=invoice_id)

    def _pay(self, invoice, amount):
        resp = self.client.post(
            "/api/purchasing/payments/",
            {
                "branch": self.branch.pk,
                "supplier": self.supplier.pk,
                "treasury_account": self.cash.pk,
                "payment_date": str(self.today),
                "amount": amount,
                "allocations_input": [{"invoice": invoice.pk, "amount": amount}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data

    def _posted_return(self, invoice):
        body = {
            "branch": self.branch.pk,
            "supplier": self.supplier.pk,
            "purchase_invoice": invoice.pk,
            "return_date": str(self.today),
            "lines": [
                {
                    "product": self.product.pk,
                    "invoice_line": invoice.lines.first().pk,
                    "quantity": "2",
                    "unit_cost": "100",
                    "tax_rate": "0",
                }
            ],
        }
        resp = self.client.post("/api/purchasing/returns/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        return_id = resp.data["id"]
        resp = self.client.post(f"/api/purchasing/returns/{return_id}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        return PurchaseReturn.objects.get(pk=return_id)

    def _refund(self, purchase_return, amount="200"):
        refund = SupplierRefund.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_return=purchase_return,
            method=SupplierRefund.Method.CASH,
            treasury_account=self.cash,
            refund_date=self.today,
            amount=Decimal(amount),
        )
        return post_supplier_refund(refund, user=self.user)

    def test_aging_shows_no_phantom_advance_after_a_refunded_return(self):
        invoice = self._posted_invoice()
        self._pay(invoice, "200")
        purchase_return = self._posted_return(invoice)
        self._refund(purchase_return, "200")

        # الدفتر والمستحق الفرعي صفر.
        self.assertEqual(self._balance("2000"), Decimal("0.00"))
        self.assertEqual(supplier_outstanding(self.company, self.supplier), Decimal("0.00"))

        aging = ap_aging(self.company, self.today)
        row = next((r for r in aging["suppliers"] if r["supplier_id"] == self.supplier.pk), None)
        if row is not None:
            self.assertEqual(Decimal(str(row["total"])), Decimal("0.00"))
            self.assertEqual(Decimal(str(row["advances"])), Decimal("0.00"), "فائض وهمي بعد استرداد المرتجع")
            self.assertEqual(Decimal(str(row["net_total"])), Decimal("0.00"))
        self.assertEqual(Decimal(str(aging["advances"])), Decimal("0.00"))
        self.assertEqual(Decimal(str(aging["net_total"])), Decimal("0.00"))
        self.assertEqual(Decimal(str(aging["total"])), Decimal("0.00"))
