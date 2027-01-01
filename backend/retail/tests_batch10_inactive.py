"""دفعة 10 — محتمل: صنف/عميل موقوف يُتعامل عليه.

الإيقاف يعني «لا مزيد من التعامل»: صنف موقوف لا يدخل فاتورة بيع،
وعميل موقوف لا تُصدر له فاتورة. أما صنف أُوقف بعد بيعه فيبقى قابلًا
للرد بمرتجع — الإيقاف يمنع البيع الجديد لا عكس بيع قديم.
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
from retail.models import Product, SalesInvoice, SalesReturn
from retail.services import post_sales_return
from treasury.models import TreasuryAccount, TreasuryTransaction
from treasury.services import post_treasury_transaction


def make_company():
    company = create_company_with_setup(name="شركة الموقوف")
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


class InactivePartyTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=Decimal("0"))
        self.product = Product.objects.create(
            company=self.company,
            name="صنف",
            sku="INACT-1",
            purchase_price=Decimal("100"),
            sale_price=Decimal("150"),
            cost_method="AVG",
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("5"),
            unit_cost=Decimal("100"),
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

    def _invoice(self, product=None, customer=None, quantity="1"):
        return self.client.post(
            "/api/retail/invoices/",
            {
                "branch": self.branch.pk,
                "customer": (customer or self.customer).pk,
                "invoice_date": str(self.today),
                "payment_method": "CREDIT",
                "lines": [
                    {
                        "product": (product or self.product).pk,
                        "quantity": quantity,
                        "unit_price": "150",
                        "tax_rate": "0",
                    }
                ],
            },
            format="json",
        )

    def test_inactive_product_refused(self):
        self.product.is_active = False
        self.product.save(update_fields=["is_active"])
        resp = self._invoice()
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("موقوف", str(resp.data))

    def test_inactive_customer_refused(self):
        self.customer.is_active = False
        self.customer.save(update_fields=["is_active"])
        resp = self._invoice()
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("موقوف", str(resp.data))

    def test_return_of_product_deactivated_after_sale_still_posts(self):
        resp = self._invoice(quantity="2")
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self.client.post(f"/api/retail/invoices/{resp.data['id']}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        invoice = SalesInvoice.objects.get(pk=resp.data["id"])
        # الصنف أُوقف بعد البيع: المرتجع يبقى مسموحًا.
        self.product.is_active = False
        self.product.save(update_fields=["is_active"])
        ret = SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            sales_invoice=invoice,
            return_date=self.today,
        )
        ret.lines.create(
            product=self.product,
            invoice_line=invoice.lines.first(),
            quantity=Decimal("1"),
            unit_price=Decimal("150"),
            tax_rate=Decimal("0"),
        )
        post_sales_return(ret, created_by=self.user)
        ret.refresh_from_db()
        self.assertEqual(ret.status, SalesReturn.Status.POSTED)
