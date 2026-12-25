"""تصحيحات مراجعة ميوز على CON-1 وCON-2 (٢٠ ديسمبر).

كل تست هنا يثبت الحالة التي كانت خاطئة قبل التصحيح:
- الختامي يُكتشف بقيمة المنفَّذ قبل الغرامة، وإلا بقي رصيد في 2140.
- سقف الاسترداد في الختامي = الصافي + المحجوز، والزيادة تُخصم من المحجوز.
- لا دفعة مقدمة على عقد مكتمل الفواتير أو قيمته صفر.
- دفعة بنسبة 0% لا تستهلك حصة دفعة أخرى.
- غرامة تساوي قيمة المستخلص تُخصم فعلًا (min) بدل صفر.
- غرامة المستخلص تُحسب حتى تاريخ المستخلص لا حتى تاريخ التسليم المسجَّل.
"""

import datetime
from decimal import Decimal as D

from django.test import TestCase, override_settings

from accounting.services import effective_journal_lines

from .models import BillingLine, ContractAdvance, ProgressBilling
from .serializers import ContractPenaltySettlementSerializer
from .services import (
    approve_billing,
    contract_advance_remaining,
    create_contract_advance,
    late_penalty_for,
)
from .tests_con1_fixes import ContractingCon1Tests

YEAR = 2026
TODAY = datetime.date(YEAR, 12, 19)


class _Base(TestCase):
    def setUp(self):
        # العقد بنسبة محجوز ٠ لأن هذه التستات لا تختبر المحجوز: المستخلص
        # هنا بنسبة ٠ (حارس بند ٦٩ يرفض نسبة أقل من نسبة العقد).
        ContractingCon1Tests.setUp(self)
        self.contract.retention_rate = D("0")
        self.contract.save(update_fields=["retention_rate"])

    def gl(self, code):
        rows = effective_journal_lines(self.company).filter(account__code=code)
        return sum((row.debit - row.credit for row in rows), D("0"))

    def billing(self, quantity, billing_date, retention_rate=D("0"), tax_rate=D("0")):
        billing = ProgressBilling.objects.create(
            company=self.company,
            project=self.project,
            contract=self.contract,
            billing_date=billing_date,
            retention_rate=retention_rate,
            tax_rate=tax_rate,
            created_by=self.user,
        )
        BillingLine.objects.create(
            billing=billing, boq_item=self.boq, executed_quantity=D(quantity), unit_price=D("1000")
        )
        return approve_billing(billing.pk, company=self.company, actor=self.approver)

    def advance(self, amount, rate="10.00", advance_date=None):
        return create_contract_advance(
            company=self.company,
            contract=self.contract,
            treasury_account=self.cash,
            advance_date=advance_date or datetime.date(YEAR, 1, 15),
            amount=D(amount),
            recovery_rate=D(rate),
            user=self.approver,
        )

    def late_contract(self, amount="1000000"):
        self.contract.amount = D(amount)
        self.contract.end_date = datetime.date(YEAR, 6, 30)
        self.contract.actual_delivery_date = datetime.date(YEAR, 12, 19)
        self.contract.late_penalty_rate = D("0.50")
        self.contract.late_penalty_cap_pct = D("10.00")
        self.contract.save(
            update_fields=[
                "amount",
                "end_date",
                "actual_delivery_date",
                "late_penalty_rate",
                "late_penalty_cap_pct",
            ]
        )


@override_settings(TEST_TODAY=TODAY)
class FinalBillingDetectionTests(_Base):
    def test_final_billing_with_a_penalty_still_clears_2140(self):
        self.late_contract()
        self.advance("100000")
        billing = self.billing("1000", datetime.date(YEAR, 12, 10))
        # الغرامة 10% من مليون = 100,000، والمنفَّذ مليون ⇒ الختامي.
        self.assertEqual(billing.late_penalty_amount, D("100000.00"))
        self.assertEqual(billing.amount, D("900000.00"))
        self.assertEqual(billing.advance_deducted, D("100000.00"))
        self.assertEqual(self.gl("2140"), D("0"))
        self.assertEqual(contract_advance_remaining(self.contract), D("0.00"))

    def test_final_is_detected_from_cumulative_executed_not_post_penalty_amount(self):
        # مثال المراجعة حرفيًا: عقد 1,000,000 · مقدمة 150,000 بنسبة 10% ·
        # مستخلص 600,000 بغرامة 50,000 (amount المحفوظ 550,000) · ثم 400,000.
        # المقارنة بـamount كانت تعطي 950,000 < قيمة العقد فلا ختامي،
        # ويبقى 50,000 عالقًا في 2140.
        self.contract.amount = D("1000000")
        self.contract.end_date = datetime.date(YEAR, 6, 30)
        self.contract.actual_delivery_date = datetime.date(YEAR, 7, 10)  # ١٠ أيام
        self.contract.late_penalty_rate = D("0.50")
        self.contract.late_penalty_cap_pct = D("10.00")
        self.contract.save(
            update_fields=[
                "amount",
                "end_date",
                "actual_delivery_date",
                "late_penalty_rate",
                "late_penalty_cap_pct",
            ]
        )
        self.advance("150000", rate="10.00")
        first = self.billing("600", datetime.date(YEAR, 8, 1))
        self.assertEqual(first.late_penalty_amount, D("50000.00"))
        self.assertEqual(first.amount, D("550000.00"))
        second = self.billing("400", datetime.date(YEAR, 9, 1))
        self.assertEqual(second.late_penalty_amount, D("0.00"))
        # الختامي: 600,000 منفَّذ سابقًا + 400,000 = قيمة العقد. الأول استرد
        # 10% من صافيه بعد الغرامة (55,000)، والختامي يسترد المتبقي 95,000.
        self.assertEqual(first.advance_deducted, D("55000.00"))
        self.assertEqual(second.advance_deducted, D("95000.00"))
        self.assertEqual(self.gl("2140"), D("0"))
        self.assertEqual(contract_advance_remaining(self.contract), D("0.00"))

    def test_final_billing_funds_the_advance_from_retention_when_net_is_not_enough(self):
        self.late_contract()
        self.advance("900000")
        # حارس نسبة المحجوز: نسبة المستخلص = نسبة العقد بالضبط، فتُضبط
        # نسبة العقد على ١٠٪ قبل إصدار المستخلص.
        self.contract.retention_rate = D("10")
        self.contract.save(update_fields=["retention_rate"])
        billing = self.billing("1000", datetime.date(YEAR, 12, 10), retention_rate=D("10"))
        # الصافي 810,000 والمتبقي من المقدمة 900,000 ⇒ يُخصم المحجوز 90,000.
        self.assertEqual(billing.advance_deducted, D("900000.00"))
        self.assertEqual(billing.retention_amount, D("0.00"))
        self.assertEqual(billing.net_amount, D("0.00"))
        self.assertEqual(self.gl("2140"), D("0"))
        self.assertEqual(self.gl("1310"), D("0"))


@override_settings(TEST_TODAY=TODAY)
class AdvanceCreationGuardsTests(_Base):
    def test_advance_on_a_fully_invoiced_contract_is_refused(self):
        self.contract.amount = D("40000")
        self.contract.save(update_fields=["amount"])
        self.billing("40", datetime.date(YEAR, 6, 15))
        with self.assertRaisesMessage(ValueError, "مكتمل الفواتير"):
            self.advance("5000")

    def test_advance_on_a_zero_value_contract_is_refused(self):
        self.contract.amount = D("0")
        self.contract.save(update_fields=["amount"])
        with self.assertRaisesMessage(ValueError, "قيمة العقد صفر"):
            self.advance("5000")

    def test_zero_rate_advance_does_not_consume_another_advances_share(self):
        self.contract.amount = D("1000000")
        self.contract.save(update_fields=["amount"])
        free = self.advance("100000", rate="0.00", advance_date=datetime.date(YEAR, 1, 10))
        paid = self.advance("50000", rate="10.00", advance_date=datetime.date(YEAR, 1, 20))
        billing = self.billing("400", datetime.date(YEAR, 6, 15))
        self.assertEqual(billing.advance_deducted, D("40000.00"))
        self.assertEqual(free.remaining_amount, D("100000.00"))
        self.assertEqual(paid.remaining_amount, D("10000.00"))
        self.assertEqual(ContractAdvance.objects.filter(pk=free.pk).get().recoveries.count(), 0)


@override_settings(TEST_TODAY=TODAY)
class PenaltyRulesTests(_Base):
    def test_penalty_equal_to_the_billing_is_deducted_not_skipped(self):
        # 20 يومًا × 0.5% × 400,000 = 40,000 = قيمة المستخلص نفسه.
        self.contract.amount = D("400000")
        self.contract.end_date = datetime.date(YEAR, 6, 30)
        self.contract.actual_delivery_date = datetime.date(YEAR, 7, 20)
        self.contract.late_penalty_rate = D("0.50")
        self.contract.late_penalty_cap_pct = D("10.00")
        self.contract.save(
            update_fields=[
                "amount",
                "end_date",
                "actual_delivery_date",
                "late_penalty_rate",
                "late_penalty_cap_pct",
            ]
        )
        billing = self.billing("40", datetime.date(YEAR, 7, 20))
        self.assertEqual(billing.status, ProgressBilling.Status.APPROVED)
        self.assertEqual(billing.late_penalty_amount, D("40000.00"))
        self.assertEqual(billing.amount, D("0.00"))
        # القيد غير صفري: إيراد المنفَّذ 40,000 وخصم الغرامة 40,000.
        self.assertEqual(self.gl("4300"), D("0"))
        self.assertEqual(self.gl("1100"), D("0"))

    def test_penalty_stops_at_the_billing_date_not_the_recorded_delivery(self):
        self.contract.end_date = datetime.date(YEAR, 6, 30)
        self.contract.actual_delivery_date = datetime.date(YEAR, 9, 29)  # ٩١ يومًا
        self.contract.late_penalty_rate = D("0.50")
        self.contract.late_penalty_cap_pct = D("10.00")
        self.contract.save(
            update_fields=["end_date", "actual_delivery_date", "late_penalty_rate", "late_penalty_cap_pct"]
        )
        info = late_penalty_for(self.contract, datetime.date(YEAR, 7, 10))
        self.assertEqual(info["days"], 10)
        self.assertEqual(info["amount"], D("50000.00"))


class PenaltySettlementSerializerTests(_Base):
    def test_amount_is_optional_so_the_outstanding_penalty_is_the_default(self):
        serializer = ContractPenaltySettlementSerializer(
            data={
                "contract": self.contract.pk,
                "settlement_date": "2026-12-05",
            }
        )
        self.assertTrue(serializer.is_valid(), serializer.errors)
