"""إنشاء صندوق النثريات يمرّ بمسلسل: تحقق حقول، رفض حقل مجهول، وتاريخ تمويل اختياري.

كان الـView يقرأ `request.data` مباشرة: حقل مجهول يمرّ صامتًا، ونص في خانة
مبلغ يصل إلى الخدمة، ولا رسالة حقل واضحة. الآن الإنشاء عبر
`PettyCashFundCreateSerializer` ثم الخدمة.
"""

import datetime
from decimal import Decimal

from hr.models import Employee
from petty_cash.models import PettyCashFund
from petty_cash.tests import PettyCashTestBase, make_company
from treasury.models import TreasuryTransaction


class FundCreateSerializerTests(PettyCashTestBase):
    def _body(self, **overrides):
        body = {
            "name": "صندوق المكتب",
            "code": "PC-01",
            "custodian": self.emp.pk,
            "approved_amount": "10000",
            "initial_funding_amount": "4000",
            "funding_treasury_account": self.cash.pk,
        }
        body.update(overrides)
        return body

    def test_create_through_serializer_succeeds(self):
        resp = self.client.post("/api/petty_cash/funds/", self._body(), format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        fund = PettyCashFund.objects.get(company=self.company, code="PC-01")
        self.assertEqual(fund.approved_amount, Decimal("10000"))
        self.assertEqual(resp.data["name"], "صندوق المكتب")

    def test_missing_required_field_is_named(self):
        body = self._body()
        body.pop("name")
        resp = self.client.post("/api/petty_cash/funds/", body, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("name", resp.data)

    def test_unknown_field_is_refused(self):
        resp = self.client.post("/api/petty_cash/funds/", self._body(bogus_field="x"), format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("bogus_field", resp.data)

    def test_non_numeric_amount_is_refused_at_field_level(self):
        resp = self.client.post("/api/petty_cash/funds/", self._body(approved_amount="كثير"), format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("approved_amount", resp.data)

    def test_funding_above_approved_is_refused(self):
        resp = self.client.post(
            "/api/petty_cash/funds/",
            self._body(approved_amount="1000", initial_funding_amount="5000"),
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertFalse(PettyCashFund.objects.filter(code="PC-01").exists())

    def test_foreign_company_custodian_is_refused(self):
        other_company, other_branch, _user, _roles = make_company(username="other-admin")

        foreign = Employee.objects.create(
            company=other_company,
            code="E900",
            full_name_ar="موظف شركة أخرى",
            branch=other_branch,
            hire_date=datetime.date(2026, 1, 1),
        )
        resp = self.client.post("/api/petty_cash/funds/", self._body(custodian=foreign.pk), format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("custodian", resp.data)

    def test_funding_date_defaults_to_today(self):
        resp = self.client.post("/api/petty_cash/funds/", self._body(), format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        fund = PettyCashFund.objects.get(code="PC-01")
        funding = TreasuryTransaction.objects.get(pk=fund.funding_transaction_id)
        self.assertEqual(funding.transaction_date, datetime.date.today())

    def test_explicit_funding_date_is_used(self):
        resp = self.client.post("/api/petty_cash/funds/", self._body(funding_date="2026-01-05"), format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        fund = PettyCashFund.objects.get(code="PC-01")
        self.assertEqual(
            TreasuryTransaction.objects.get(pk=fund.funding_transaction_id).transaction_date,
            datetime.date(2026, 1, 5),
        )
