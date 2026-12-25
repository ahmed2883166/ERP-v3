"""خدمي 1 (عالٍ): إنهاء عقد فاتورة دورته مسدّدة كان يقلب 1100 سالبًا.

فاتورة يونيو 10,000 + ضريبة 14% = 11,400 مسدّدة، إنهاء 15/6:
تسوية الأيام غير المستخدمة 5,000 + 700 ضريبة = 5,700. قبل الإصلاح
إشعار دائن بلا خزينة يخصم 5,700 من 1100 فيصير ‎-5,700 ولا نقد يخرج.
بعد الإصلاح: الذمة تُخفَّض بقدر المستحق فقط، والزائد مقدمة عميل
دائنة على 2140 تُخصم من فاتورة لاحقة أو تُردّ بمستند رد مقدمة.
"""

from decimal import Decimal

from django.db.models import Sum

from accounting.models import JournalLine
from accounting.services import get_account
from retail.models import SalesInvoice
from retail.services import invoice_remaining_for_allocation
from treasury.models import TreasuryAccount

from .tests import ServicesBase


def _balance(company, code):
    row = JournalLine.objects.filter(entry__company=company, account__code=code).aggregate(
        debit=Sum("debit"), credit=Sum("credit")
    )
    return (row["debit"] or Decimal("0")) - (row["credit"] or Decimal("0"))


class TerminatePaidCycleTests(ServicesBase):
    def _contract_with_june_cycle(self):
        contract = self.make_contract(
            title="اشتراك شهري",
            billing_mode="MONTHLY",
            price="10000",
            tax_rate="14",
            start_date="2026-06-01",
        )
        self.activate_contract(contract["id"])
        resp = self.client.post(
            f"/api/services/contracts/{contract['id']}/generate-cycle/",
            {"period": "2026-06-01"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice_id = resp.data["sales_invoice"]
        self.post_sales_invoice(invoice_id)
        invoice = SalesInvoice.objects.get(pk=invoice_id)
        self.assertEqual(invoice.total, Decimal("11400.00"))
        return contract["id"], invoice

    def _pay(self, invoice, amount):
        treasury, _ = TreasuryAccount.objects.get_or_create(
            company=self.company,
            name="الصندوق",
            defaults={
                "kind": TreasuryAccount.Kind.CASH,
                "account": get_account(self.company, "1000"),
                "branch": self.branch,
            },
        )
        resp = self.client.post(
            "/api/retail/customer-receipts/",
            {
                "branch": self.branch.pk,
                "customer": self.customer.pk,
                "treasury_account": treasury.pk,
                "amount": str(amount),
                "receipt_date": "2026-06-10",
                "allocations_input": [{"invoice": invoice.pk, "amount": str(amount)}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)

    def _terminate(self, contract_id):
        resp = self.client.post(
            f"/api/services/contracts/{contract_id}/terminate/",
            {"termination_date": "2026-06-15", "reason": "طلب العميل"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp

    def test_fully_paid_cycle_settlement_becomes_customer_advance_not_negative_ar(self):
        contract_id, invoice = self._contract_with_june_cycle()
        self._pay(invoice, "11400")
        self.assertEqual(_balance(self.company, "1100"), Decimal("0.00"))

        resp = self._terminate(contract_id)

        # settlement في الرد قبل الضريبة؛ الإشعار الدائن بإجماليه 5,700.
        self.assertEqual(Decimal(resp.data["settlement"]), Decimal("5000.00"))
        # لا ذمة سالبة: 1100 صفر، والتسوية كلها مقدمة دائنة للعميل.
        self.assertEqual(_balance(self.company, "1100"), Decimal("0.00"))
        self.assertEqual(_balance(self.company, "2140"), Decimal("-5700.00"))
        self.assertEqual(invoice_remaining_for_allocation(self.company, invoice), Decimal("0.00"))
        credit_note = invoice.returns.get(status="POSTED")
        self.assertEqual(credit_note.refund_ar_amount, Decimal("0.00"))
        self.assertEqual(credit_note.total, Decimal("5700.00"))

    def test_partially_paid_cycle_splits_between_ar_and_advance(self):
        contract_id, invoice = self._contract_with_june_cycle()
        self._pay(invoice, "9000")
        self.assertEqual(_balance(self.company, "1100"), Decimal("2400.00"))

        self._terminate(contract_id)

        # مستحق 2,400 يُقفل من الذمة، والزائد 3,300 مقدمة للعميل.
        self.assertEqual(_balance(self.company, "1100"), Decimal("0.00"))
        self.assertEqual(_balance(self.company, "2140"), Decimal("-3300.00"))
        self.assertEqual(invoice_remaining_for_allocation(self.company, invoice), Decimal("0.00"))
        credit_note = invoice.returns.get(status="POSTED")
        self.assertEqual(credit_note.refund_ar_amount, Decimal("2400.00"))

    def test_unpaid_cycle_settlement_reduces_ar_only(self):
        contract_id, invoice = self._contract_with_june_cycle()

        self._terminate(contract_id)

        self.assertEqual(_balance(self.company, "1100"), Decimal("5700.00"))
        self.assertEqual(_balance(self.company, "2140"), Decimal("0.00"))
        self.assertEqual(invoice_remaining_for_allocation(self.company, invoice), Decimal("5700.00"))
