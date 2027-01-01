"""اختبارات أعمار الذمم الدائنة + المتأخر عن الاستحقاق (مرآة AR aging)."""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account, seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import activate_core_modules, activate_activity
from partners.models import PaymentTerm
from partners.services import create_supplier_with_opening
from permissions.services import assign_role, seed_default_roles
from purchasing.services import create_supplier_payment
from reports.services import ap_aging, ar_aging
from retail.models import Product
from treasury.models import TreasuryAccount


def make_company():
    company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
    # عبور رأس السنة: فتح فترات السنة السابقة والقادمة (إعداد اختبارات فقط).
    from core.test_support import open_rollover_periods

    open_rollover_periods(company)
    seed_default_chart(company)
    activate_core_modules(company)
    activate_activity(company, "retail")  # المشتريات ضمن نشاط التجزئة
    activate_activity(company, "retail")
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    user = User.objects.create_user(
        username="admin", password="<redacted>", role=User.Role.ADMIN, company=company, branch=branch
    )
    assign_role(user, roles["admin"], company, branch)
    return company, branch, user


class ApAgingTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.today = datetime.date.today()
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
        )
        from treasury.services import post_treasury_transaction

        post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind="RECEIPT",
            amount=Decimal("100000"),
            transaction_date=self.today,
            description="تمويل",
        )
        self.product = Product.objects.create(
            company=self.company,
            name="صنف أ",
            sku="A1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        self.term30 = PaymentTerm.objects.create(company=self.company, name="آجل 30", days=30)
        self.supplier = create_supplier_with_opening(
            company=self.company, name="مورّد", opening_balance=Decimal("1000"), payment_term=self.term30
        )

    def _invoice(self, date, quantity="20"):
        resp = self.client.post(
            "/api/purchasing/invoices/",
            {
                "branch": self.branch.pk,
                "supplier": self.supplier.pk,
                "invoice_date": str(date),
                "lines": [{"product": self.product.pk, "quantity": quantity, "unit_cost": "100", "tax_rate": "0"}],
            },
            format="json",
        )
        assert resp.status_code == 201, resp.content
        resp = self.client.post(f"/api/purchasing/invoices/{resp.data['id']}/post/", {}, format="json")
        assert resp.status_code == 200, resp.content
        return resp.data["id"]

    def test_ap_aging_buckets_and_opening(self):
        # الشرائح من تاريخ الاستحقاق (شرط 30 يومًا): فاتورة قبل 40
        # يومًا (2000) استحقت قبل 10 أيام فهي 1–30 متأخرة، وقبل
        # 10 أيام (1000) لم تستحق بعد فهي جارية.
        self._invoice(self.today - datetime.timedelta(days=40))
        self._invoice(self.today - datetime.timedelta(days=10), quantity="10")
        result = ap_aging(self.company, self.today)
        # 1000 فاتورة جارية + 1000 رصيد افتتاحي ساري اليوم (L-034).
        self.assertEqual(Decimal(result["buckets"]["current"]), Decimal("2000"))
        self.assertEqual(Decimal(result["buckets"]["1_30"]), Decimal("2000"))
        self.assertEqual(Decimal(result["buckets"]["31_60"]), Decimal("0"))
        self.assertEqual(Decimal(result["buckets"]["61_90"]), Decimal("0"))
        # الرصيد الافتتاحي ساري اليوم ⇒ «جارٍ» لا 90+ (L-034).
        self.assertEqual(Decimal(result["buckets"]["over_90"]), Decimal("0"))
        self.assertEqual(Decimal(result["total"]), Decimal("4000"))
        self.assertEqual(len(result["suppliers"]), 1)
        self.assertEqual(result["suppliers"][0]["supplier_name"], "مورّد")

    def test_ap_aging_payment_consumes_opening_first(self):
        self._invoice(self.today - datetime.timedelta(days=40))
        create_supplier_payment(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            treasury_account=self.cash,
            payment_date=self.today,
            amount=Decimal("500"),
            user=self.user,
        )
        result = ap_aging(self.company, self.today)
        # الدفعة 500 استهلكت الرصيد الافتتاحي أولًا: يتبقى 500 ساريًا اليوم ⇒ «جارٍ» (L-034).
        self.assertEqual(Decimal(result["buckets"]["current"]), Decimal("500"))
        self.assertEqual(Decimal(result["buckets"]["over_90"]), Decimal("0"))
        self.assertEqual(Decimal(result["total"]), Decimal("2500"))

    def test_ap_aging_overdue_by_due_date(self):
        # شرط 30 يومًا: فاتورة قبل 40 يومًا استحقت قبل 10 أيام (متأخرة)،
        # فاتورة قبل 10 أيام تستحق بعد 20 يومًا (غير متأخرة).
        self._invoice(self.today - datetime.timedelta(days=40))
        self._invoice(self.today - datetime.timedelta(days=10), quantity="10")
        result = ap_aging(self.company, self.today)
        # المتأخر يشمل الرصيد الافتتاحي (1000 في 90+): 2000 + 1000.
        self.assertEqual(Decimal(result["overdue"]), Decimal("3000"))
        self.assertEqual(Decimal(result["suppliers"][0]["overdue"]), Decimal("3000"))

    def test_ap_aging_endpoint(self):
        resp = self.client.get(f"/api/reports/ap-aging/?company={self.company.pk}")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertIn("buckets", resp.data)
        self.assertIn("suppliers", resp.data)
        self.assertIn("overdue", resp.data)

    def test_ar_aging_overdue_key_exists(self):
        result = ar_aging(self.company, self.today)
        self.assertIn("overdue", result)
        self.assertEqual(Decimal(result["overdue"]), Decimal("0"))
