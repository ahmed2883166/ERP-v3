"""ه٢ — واجهة عمولة المندوب: نسبة لكل مندوب، رصيد مستحق، وسداد من الخزينة.

الحساب والترحيل كانا موجودين ومتستين في الخدمات؛ الناقص كان الـendpoints.
هنا نثبت: النسبة تُقرأ مع الرصيد، والسداد يُرحّل ولا يتجاوز المستحق.
"""

from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import seed_default_chart
from core.models import User
from core.services import create_company_with_setup, create_fiscal_year
from core.testing import unique_company_name
from modules.services import activate_activity, activate_core_modules
from permissions.services import assign_role, seed_default_roles
from retail.models import SalesmanCommission, SalesmanCommissionSettlement
from treasury.models import TreasuryAccount


class SalesmanCommissionApiTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
        create_fiscal_year(self.company, 2027)
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        activate_activity(self.company, "retail")
        roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.admin = User.objects.create_user(
            username="comm-admin", password="x", role=User.Role.ADMIN, company=self.company, branch=self.branch
        )
        assign_role(self.admin, roles["admin"], self.company, self.branch)
        self.salesman = User.objects.create_user(
            username="comm-sales", password="x", role=User.Role.SALES, company=self.company, branch=self.branch
        )
        from accounting.models import ChartOfAccount
        from retail.models import SalesmanCommissionSettings

        # ربط حسابات العمولة شرط للترحيل — بدونه الرسالة تخصّ الربط لا المبلغ.
        SalesmanCommissionSettings.objects.update_or_create(
            company=self.company,
            defaults={
                "expense_account": ChartOfAccount.objects.filter(
                    company=self.company, kind=ChartOfAccount.Kind.EXPENSE
                ).first(),
                "payable_account": ChartOfAccount.objects.filter(
                    company=self.company, kind=ChartOfAccount.Kind.LIABILITY
                ).first(),
            },
        )
        cash = ChartOfAccount.objects.filter(company=self.company, code="1010").first()
        self.treasury = TreasuryAccount.objects.create(
            company=self.company, name="الخزينة", branch=self.branch, account=cash
        )

    def _client(self):
        client = APIClient()
        client.force_authenticate(user=self.admin)
        return client

    def test_rate_is_listed_with_outstanding(self):
        SalesmanCommission.objects.create(company=self.company, salesman=self.salesman, rate=Decimal("2.5"))
        resp = self._client().get(f"/api/retail/salesman-commissions/?company={self.company.pk}")
        self.assertEqual(resp.status_code, 200, resp.content)
        rows = resp.json()
        rows = rows["results"] if isinstance(rows, dict) else rows
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["rate"], "2.50")
        self.assertEqual(Decimal(rows[0]["outstanding"]), Decimal("0.00"))

    def test_settlement_over_outstanding_is_refused(self):
        resp = self._client().post(
            f"/api/retail/salesman-commission-settlements/?company={self.company.pk}",
            {
                "company": self.company.pk,
                "branch": self.branch.pk,
                "salesman": self.salesman.pk,
                "treasury_account": self.treasury.pk,
                "settlement_date": "2027-01-10",
                "amount": "500.00",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("أكبر من العمولة المستحقة", resp.json()["detail"])
        # لم يُترك سند معلّق بلا قيد.
        self.assertEqual(SalesmanCommissionSettlement.objects.filter(company=self.company).count(), 0)
