"""بند ٤ (الشركاء/المنخفض): فلتر «إظهار الأرصدة الصفرية» في أعمار الذمم الدائنة.

المورد الذي له حركة حتى التاريخ ورصيده صفر (فاتورة سُدّدت بالكامل) كان
يغيب عن التقرير تمامًا، فيُقرأ غيابه «بيانات ناقصة» بدل «رصيد صفر».
الفلتر اختياري، مطفّي افتراضيًا، ويُطبَّق على الخادم؛ وصفوفه تُعلَّم
`zero_balance=True` صراحةً.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account, seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import activate_activity, activate_core_modules
from partners.models import PaymentTerm
from partners.services import create_supplier_with_opening
from permissions.services import assign_role, seed_default_roles
from purchasing.services import create_supplier_payment
from reports.services import ap_aging
from retail.models import Product
from treasury.models import TreasuryAccount
from treasury.services import post_treasury_transaction


def make_company():
    company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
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


class ApAgingZeroBalanceFilterTests(TestCase):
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
        # مورّد مسدَّد بالكامل: فاتورته سُدّدت كلها فصار رصيده صفرًا.
        self.settled = create_supplier_with_opening(
            company=self.company, name="مورّد مسدَّد", opening_balance=Decimal("0"), payment_term=self.term30
        )
        # مورّد له رصيد قائم — يجب ألا يتأثر بالفلتر.
        self.open_supplier = create_supplier_with_opening(
            company=self.company, name="مورّد قائم", opening_balance=Decimal("0"), payment_term=self.term30
        )

    def _invoice(self, supplier, quantity="10"):
        resp = self.client.post(
            "/api/purchasing/invoices/",
            {
                "branch": self.branch.pk,
                "supplier": supplier.pk,
                "invoice_date": str(self.today),
                "lines": [{"product": self.product.pk, "quantity": quantity, "unit_cost": "100", "tax_rate": "0"}],
            },
            format="json",
        )
        assert resp.status_code == 201, resp.content
        resp = self.client.post(f"/api/purchasing/invoices/{resp.data['id']}/post/", {}, format="json")
        assert resp.status_code == 200, resp.content
        return resp.data["id"]

    def _settle(self, supplier, amount):
        create_supplier_payment(
            company=self.company,
            branch=self.branch,
            supplier=supplier,
            treasury_account=self.cash,
            payment_date=self.today,
            amount=amount,
            user=self.user,
        )

    def _arrange(self):
        # مسدَّد: فاتورة 1000 ودُفعت 1000 ⇒ صفر بلا فائض.
        self._invoice(self.settled)
        self._settle(self.settled, Decimal("1000"))
        # قائم: فاتورة 1000 بلا سداد.
        self._invoice(self.open_supplier, quantity="10")

    def test_zero_supplier_hidden_by_default(self):
        self._arrange()
        result = ap_aging(self.company, self.today)
        names = [s["supplier_name"] for s in result["suppliers"]]
        self.assertEqual(names, ["مورّد قائم"])
        self.assertFalse(any(s.get("zero_balance") for s in result["suppliers"]))

    def test_zero_supplier_listed_when_flag_on(self):
        self._arrange()
        result = ap_aging(self.company, self.today, include_zero=True)
        rows = {s["supplier_name"]: s for s in result["suppliers"]}
        self.assertIn("مورّد مسدَّد", rows)
        zero = rows["مورّد مسدَّد"]
        # الرصيد صفر صريح، وليس صفًا ناقص البيانات.
        self.assertTrue(zero["zero_balance"])
        self.assertEqual(Decimal(zero["total"]), Decimal("0"))
        self.assertEqual(Decimal(zero["net_total"]), Decimal("0"))
        self.assertEqual(Decimal(zero["overdue"]), Decimal("0"))
        # المورد القائم كما هو، ومعلَّم بأنه غير صفري.
        self.assertFalse(rows["مورّد قائم"]["zero_balance"])
        self.assertEqual(Decimal(rows["مورّد قائم"]["total"]), Decimal("1000"))

    def test_totals_unchanged_by_flag(self):
        self._arrange()
        plain = ap_aging(self.company, self.today)
        with_zero = ap_aging(self.company, self.today, include_zero=True)
        self.assertEqual(plain["total"], with_zero["total"])
        self.assertEqual(plain["net_total"], with_zero["net_total"])
        self.assertEqual(plain["overdue"], with_zero["overdue"])
        self.assertEqual(plain["buckets"], with_zero["buckets"])

    def test_endpoint_query_param(self):
        self._arrange()
        base = f"/api/reports/ap-aging/?company={self.company.pk}&as_of={self.today}"
        plain = self.client.get(base)
        self.assertEqual(plain.status_code, 200, plain.content)
        self.assertEqual([s["supplier_name"] for s in plain.data["suppliers"]], ["مورّد قائم"])
        filtered = self.client.get(f"{base}&include_zero=1")
        self.assertEqual(filtered.status_code, 200, filtered.content)
        names = [s["supplier_name"] for s in filtered.data["suppliers"]]
        self.assertIn("مورّد مسدَّد", names)
        self.assertIn("مورّد قائم", names)
        zero = next(s for s in filtered.data["suppliers"] if s["supplier_name"] == "مورّد مسدَّد")
        self.assertTrue(zero["zero_balance"])
