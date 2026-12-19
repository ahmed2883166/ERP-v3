"""كشف صاحب العربية = رصيد 2000: استحقاق التسليم + التسوية + الدفعة.

قبل الإصلاح: فرع المورّد في partner_statement يقرأ مستندات المشتريات فقط،
فلا يرى قيد استحقاق صاحب العربية عند التسليم (waybill_owner_entitlement،
دائن 2000) ولا تسويته (owner_settlement_deductions، مدين 2000) ولا دفعة
الخزينة. النتيجة: الدفتر يحمل رصيده والكشف يقول صفر — والمالك يبني قرار
التحصيل على الكشف.
"""

from decimal import Decimal

from logistics.tests import LogisticsBase
from reports.services import partner_statement


class OwnerStatementSettlementTests(LogisticsBase):
    def _settle(self, waybill_id):
        resp = self.client.post(
            "/api/logistics/owner-settlements/",
            {
                "branch": self.branch.pk,
                "owner": self.owner.pk,
                "waybill_ids": [waybill_id],
                "settlement_date": str(self.today),
                "treasury_account": self.treasury.pk,
                "confirm_negative_treasury": True,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data["id"]

    def _statement(self):
        return partner_statement(self.company, "supplier", self.owner, self.today, self.today)

    def test_open_waybill_appears_as_outstanding_accrual(self):
        """بوليصة مسلَّمة لم تُسوَّ بعد تظهر استحقاقًا قائمًا في كشفه."""
        self.route_price(price="10000")
        waybill = self.waybill()
        self.deliver(waybill["id"])

        statement = self._statement()

        self.assertEqual(Decimal(statement["closing_balance"]), Decimal("9000.00"))
        # الكشف = الدليل: gl يرجع مدين − دائن، فالدائن الموجب للمورّد = -gl.
        self.assertEqual(Decimal(statement["closing_balance"]), -self.gl("2000"))
        self.assertIn("استحقاق صاحب العربية", {line["doc_type"] for line in statement["lines"]})

    def test_settled_waybill_statement_matches_ledger(self):
        """بوليصتين، واحدة مسوّاة: الكشف يطابق رصيد 2000 بالقرش."""
        self.route_price(price="10000")
        first = self.waybill()
        self.deliver(first["id"])
        second = self.waybill()
        self.deliver(second["id"])
        self._settle(first["id"])

        statement = self._statement()

        self.assertEqual(Decimal(statement["closing_balance"]), -self.gl("2000"))
        # المستحق الباقي هو البوليصة الثانية وحدها.
        self.assertEqual(Decimal(statement["closing_balance"]), Decimal("9000.00"))
        labels = {line["doc_type"] for line in statement["lines"]}
        self.assertIn("استحقاق صاحب العربية", labels)
        self.assertIn("دفعة تسوية صاحب العربية", labels)
