"""MH-009 (بنود عالية، ٢٠ ديسمبر) — الإنهاء والتجديد ودورات ما بعد الإنهاء.

١) الإنهاء كان يقفل العقد ويترك دورات الأشهر التالية المولَّدة قبل الإنهاء
   قائمة بفاتورتها المرحّلة — إيراد وذمة مقابل خدمة لن تُقدَّم.
٢) التجديد كان يبدأ من تاريخ حرّ داخل شهر مفوتر فيولّد دورة للشهر نفسه على
   العقد الجديد ويُفوتر الشهر مرتين.
٣) الإشعار الدائن للإنهاء كان بلا خزينة: فاتورة مسدّدة + إنهاء = ذمة عميل
   سالبة وخزينة مبالغ فيها، والنقد لا يخرج.
"""

import datetime
from decimal import Decimal

from retail.models import SalesInvoice, SalesReturn
from retail.services import invoice_remaining_for_allocation
from services.models import ServiceBillingCycle, ServiceContract

from .tests import ServicesBase


class ServicesHighBase(ServicesBase):
    def _contract(self, price="3100", start_date=None, end_date=None):
        payload = {
            "title": "اشتراك شهري",
            "billing_mode": "MONTHLY",
            "price": price,
            "start_date": str(start_date or self.today.replace(day=1)),
        }
        if end_date is not None:
            payload["end_date"] = str(end_date)
        contract = self.make_contract(**payload)
        self.activate_contract(contract["id"])
        return ServiceContract.objects.get(pk=contract["id"])

    def _generate(self, contract, period_day, post=True):
        resp = self.client.post(
            f"/api/services/contracts/{contract.pk}/generate-cycle/",
            {"period": str(period_day)},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice_id = resp.data["sales_invoice"]
        if post:
            self.post_sales_invoice(invoice_id)
        return ServiceBillingCycle.objects.get(pk=resp.data["id"])

    def _balance(self, code):
        from accounting.services import trial_balance

        report = trial_balance(self.company)
        for row in report["rows"]:
            if row["code"] == code:
                return row["closing_balance"]
        return Decimal("0")

    def _pay_in_cash(self, invoice):
        from accounting.services import get_account
        from treasury.models import TreasuryAccount

        treasury = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="درج التحصيل",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("0"),
        )
        resp = self.client.post(
            "/api/retail/customer-receipts/",
            {
                "branch": self.branch.pk,
                "customer": invoice.customer_id,
                "treasury_account": treasury.pk,
                "receipt_date": invoice.invoice_date.isoformat(),
                "amount": str(invoice.total),
                "allocations_input": [{"invoice": invoice.pk, "amount": str(invoice.total)}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice.treasury_account = treasury
        invoice.save(update_fields=["treasury_account"])
        return treasury


class TerminationReleasesFutureCyclesTests(ServicesHighBase):
    def _contract_with_two_months(self):
        """عقد بدأ الشهر الماضي: دورة الشهر الماضي + دورة الشهر الحالي مرحّلتان."""
        month_start = self.today.replace(day=1)
        prev_month = (month_start - datetime.timedelta(days=1)).replace(day=1)
        contract = self._contract(start_date=prev_month)
        previous_cycle = self._generate(contract, prev_month)
        current_cycle = self._generate(contract, month_start)
        return contract, prev_month, previous_cycle, current_cycle

    def test_termination_cancels_and_reverses_cycles_after_the_termination_date(self):
        contract, prev_month, previous_cycle, current_cycle = self._contract_with_two_months()
        future_invoice_id = current_cycle.sales_invoice_id
        self.assertEqual(SalesInvoice.objects.get(pk=future_invoice_id).status, SalesInvoice.Status.POSTED)

        resp = self.client.post(
            f"/api/services/contracts/{contract.pk}/terminate/",
            {"termination_date": str(prev_month + datetime.timedelta(days=9)), "reason": "إنهاء"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        # الدورة اللاحقة لتاريخ الإنهاء: ملغاة وفاتورتها معكوسة.
        current_cycle.refresh_from_db()
        self.assertEqual(current_cycle.status, ServiceBillingCycle.Status.CANCELLED)
        self.assertIsNone(current_cycle.sales_invoice_id)
        self.assertEqual(SalesInvoice.objects.get(pk=future_invoice_id).status, SalesInvoice.Status.REVERSED)
        self.assertEqual(resp.data["cancelled_cycles"], [current_cycle.pk])
        # دورة شهر الإنهاء نفسها باقية (تسويتها إشعار دائن عليها).
        previous_cycle.refresh_from_db()
        self.assertNotEqual(previous_cycle.status, ServiceBillingCycle.Status.CANCELLED)
        self.assertIsNotNone(resp.data["credit_note"])
        # لا دورة جديدة بعد تاريخ الإنهاء: العقد منتهٍ والتوليد يرفضه.
        gen = self.client.post(
            f"/api/services/contracts/{contract.pk}/generate-cycle/",
            {"period": str(self.today)},
            format="json",
        )
        self.assertEqual(gen.status_code, 400, gen.content)

    def test_termination_cancels_an_unposted_draft_cycle_too(self):
        month_start = self.today.replace(day=1)
        prev_month = (month_start - datetime.timedelta(days=1)).replace(day=1)
        contract = self._contract(start_date=prev_month)
        self._generate(contract, prev_month)
        # دورة الشهر الحالي مسودة غير مرحّلة: تُحذف فاتورتها وتُلغى الدورة.
        draft_cycle = self._generate(contract, month_start, post=False)
        draft_invoice_id = draft_cycle.sales_invoice_id

        resp = self.client.post(
            f"/api/services/contracts/{contract.pk}/terminate/",
            {"termination_date": str(prev_month + datetime.timedelta(days=9)), "reason": "إنهاء"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        draft_cycle.refresh_from_db()
        self.assertEqual(draft_cycle.status, ServiceBillingCycle.Status.CANCELLED)
        self.assertIsNone(draft_cycle.sales_invoice_id)
        self.assertFalse(SalesInvoice.objects.filter(pk=draft_invoice_id).exists())


class RenewalStartsAtFirstUnbilledPeriodTests(ServicesHighBase):
    def test_renewal_refuses_a_start_inside_a_billed_month(self):
        month_start = self.today.replace(day=1)
        contract = self._contract(start_date=month_start)
        self._generate(contract, month_start)
        resp = self.client.post(
            f"/api/services/contracts/{contract.pk}/renew/",
            {"price": "4000", "start_date": str(self.today)},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("مفوترة", str(resp.data))

    def test_default_renewal_of_a_mid_month_end_starts_after_the_billed_month(self):
        month_start = self.today.replace(day=1)
        last_day = (month_start + datetime.timedelta(days=32)).replace(day=1) - datetime.timedelta(days=1)
        # عقد ينتهي في منتصف الشهر، وشهره مفوتر بالكامل (حتى نهايته).
        contract = self._contract(start_date=month_start, end_date=last_day)
        self._generate(contract, month_start)
        mid_month_end = month_start + datetime.timedelta(days=9)
        contract.end_date = mid_month_end
        contract.save(update_fields=["end_date"])

        resp = self.client.post(
            f"/api/services/contracts/{contract.pk}/renew/",
            {"price": "4000"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        renewed = ServiceContract.objects.get(pk=resp.data["id"])
        # الشهر مفوتر على العقد القديم: التجديد يبدأ أول الشهر التالي لا ١١ منه.
        self.assertEqual(renewed.start_date, last_day + datetime.timedelta(days=1))
        contract.refresh_from_db()
        # نهاية القديم لم تُمَد إلى آخر الشهر.
        self.assertEqual(contract.end_date, mid_month_end)

    def test_renewal_after_an_unbilled_month_keeps_the_earliest_unbilled_day(self):
        month_start = self.today.replace(day=1)
        prev_month = (month_start - datetime.timedelta(days=1)).replace(day=1)
        contract = self._contract(start_date=prev_month)
        # الشهر الماضي مفوتر فقط؛ الشهر الحالي غير مفوتر ⇒ التجديد يبدأ معه.
        self._generate(contract, prev_month)
        resp = self.client.post(
            f"/api/services/contracts/{contract.pk}/renew/",
            {"price": "4000", "start_date": str(month_start)},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        renewed = ServiceContract.objects.get(pk=resp.data["id"])
        self.assertEqual(renewed.start_date, month_start)


class TerminationRefundsCashTests(ServicesHighBase):
    def test_a_fully_paid_invoice_is_refunded_in_cash_and_receivable_stays_zero(self):
        month_start = self.today.replace(day=1)
        contract = self._contract(price="11400", start_date=month_start)
        cycle = self._generate(contract, month_start)
        invoice = SalesInvoice.objects.get(pk=cycle.sales_invoice_id)
        self.assertEqual(invoice.total, Decimal("11400.00"))
        self._pay_in_cash(invoice)
        self.assertEqual(self._balance("1100"), Decimal("0"))

        resp = self.client.post(
            f"/api/services/contracts/{contract.pk}/terminate/",
            {"termination_date": str(self.today), "reason": "إنهاء الخدمة"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        credit = SalesReturn.objects.get(pk=resp.data["credit_note"])
        settlement = Decimal(resp.data["settlement"])
        self.assertGreater(settlement, 0)
        # الإشعار الدائن خرج من خزينة تحصيل الفاتورة، والنقد تحرّك فعلًا.
        self.assertIsNotNone(credit.treasury_account_id, "الإشعار الدائن بلا خزينة — النقد مش هيخرج")
        self.assertEqual(self._balance("1100"), Decimal("0"))
        self.assertEqual(self._balance("1000"), invoice.total - settlement)
        self.assertEqual(self._balance("2140"), Decimal("0"))

    def test_an_unpaid_invoice_is_credited_without_cash(self):
        month_start = self.today.replace(day=1)
        contract = self._contract(price="3100", start_date=month_start)
        cycle = self._generate(contract, month_start)
        invoice = SalesInvoice.objects.get(pk=cycle.sales_invoice_id)
        self.assertEqual(invoice_remaining_for_allocation(self.company, invoice), Decimal("3100.00"))

        resp = self.client.post(
            f"/api/services/contracts/{contract.pk}/terminate/",
            {"termination_date": str(self.today), "reason": "إنهاء"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        credit = SalesReturn.objects.get(pk=resp.data["credit_note"])
        settlement = Decimal(resp.data["settlement"])
        # لا خزينة: الإشعار يخصم من الذمة وحدها، ولا 2140 ولا نقد خارج.
        self.assertIsNone(credit.treasury_account_id)
        self.assertEqual(
            invoice_remaining_for_allocation(self.company, invoice),
            (Decimal("3100") - settlement).quantize(Decimal("0.01")),
        )
        self.assertEqual(self._balance("2140"), Decimal("0"))
