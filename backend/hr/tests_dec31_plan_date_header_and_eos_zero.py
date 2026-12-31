"""٣١ ديسمبر — تاريخ سريان تعديل القسط، ورأس السلفة بعد التعديل، وصفر نهاية الخدمة يوم التعيين.

ثلاثة عيوب ظهرت أثناء بناء سلسلة سنة المرتبات:

١) تاريخ السريان الذي يقترحه البرنامج نفسه (أول الشهر القادم) كان يُرفض
   بحارس «التاريخ في المستقبل» لو أرسله العميل، فيفشل أي حفظ يعرض المقترح
   ويُرسله بينما الإرسال بلا تاريخ يمرّ. الحقل مجدول لا واقع، فيُقبل مستقبله.
٢) تعديل الخطة كان يغيّر الأقساط ويترك رأس السلفة `installment_amount`
   على قيمته القديمة، فتظهر البطاقة رقمًا والجدول رقمًا آخر.
٣) معاينة نهاية الخدمة على سجل أُعيد تعيينه **يوم التعيين** كانت تعرض
   يومًا واحدًا متناسبًا (سنوات وأشهر ٠٫٠٠ ورقم مثل ٢٧٫٤٠) — لا خدمة بعد،
   فالصفر الصريح هو الصحيح.
"""

import datetime
from decimal import Decimal

from accounting.services import get_account
from django.test import override_settings
from hr.models import EmployeeLoan, LoanInstallment
from hr.services import change_installment_amount, disburse_loan, end_of_service_amount
from hr.tests import HrTestBase

# آخر يوم في الشهر — الحالة التي ظهر فيها العيب: المقترح أول الشهر التالي.
MONTH_END = datetime.date(2026, 12, 31)
FIRST_OF_NEXT_MONTH = datetime.date(2027, 1, 1)


def _make_loan(base, reference="LOAN-PLAN"):
    loan = EmployeeLoan.objects.create(
        employee=base.employee,
        company=base.company,
        reference=reference,
        issue_date=datetime.date(2026, 12, 1),
        principal=Decimal("20000"),
        installment_count=2,
        installment_amount=Decimal("10000"),
        outstanding_balance=Decimal("20000"),
        receivable_account=get_account(base.company, "1150"),
    )
    disburse_loan(loan, base.cash, actor=base.user, disbursement_date=datetime.date(2026, 12, 5))
    loan.refresh_from_db()
    return loan


@override_settings(TEST_TODAY=MONTH_END)
class InstallmentPlanDateAndHeaderTests(HrTestBase):
    def setUp(self):
        super().setUp()
        self._fund()
        self.employee = self._employee(code="E991", basic="30000", insured=False, insurance_wage="0")
        self.loan = _make_loan(self)

    def _scheduled_amounts(self):
        return list(
            self.loan.installments.filter(status=LoanInstallment.Status.DUE)
            .order_by("due_date", "id")
            .values_list("amount", flat=True)
        )

    # ————— ١) التاريخ الذي يقترحه البرنامج يُقبل —————
    def test_plan_accepts_the_effective_date_the_program_suggests(self):
        resp = self.client.post(
            f"/api/hr/employee-loans/{self.loan.pk}/installment-plan/",
            {"amount": "900", "effective_from": str(FIRST_OF_NEXT_MONTH), "reason": "تخفيض القسط"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(Decimal(resp.data["loan"]["installment_amount"]), Decimal("900"))

    def test_plan_still_refuses_a_retroactive_date(self):
        resp = self.client.post(
            f"/api/hr/employee-loans/{self.loan.pk}/installment-plan/",
            {"amount": "900", "effective_from": "2026-12-01"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        # نص الرسالة عربي: يُقرأ من الجسم **بعد فك الترميز** — `str(bytes)`
        # يعطي تمثيلًا مثل b'["\xd8..."]' فلا يطابق العربية أبدًا.
        self.assertIn("الشهر التالي", resp.content.decode())

    # ————— ٢) رأس السلفة يتبع الخطة —————
    def test_plan_updates_the_loan_header_amount(self):
        change_installment_amount(self.loan, new_amount=Decimal("900"), actor=self.user)
        self.loan.refresh_from_db()
        self.assertEqual(Decimal(self.loan.installment_amount), Decimal("900"))
        # الجدول نفسه تغيّر كذلك: ٩٠٠ ثم آخر قسط يأخذ الباقي (١٩١٠٠).
        self.assertEqual(self._scheduled_amounts(), [Decimal("900.0000"), Decimal("19100.0000")])


@override_settings(TEST_TODAY=MONTH_END)
class EndOfServiceOnHireDateTests(HrTestBase):
    """معاينة نهاية الخدمة يوم التعيين نفسه: صفر لا يوم متناسب بلا معنى."""

    def test_zero_on_the_hire_date_itself(self):
        employee = self._employee(code="E993", basic="30000", insured=False, insurance_wage="0", hire=str(MONTH_END))
        calc = end_of_service_amount(employee, end_date=MONTH_END, salary=Decimal("30000"))
        self.assertEqual(calc["years_of_service"], "0.00")
        self.assertEqual(calc["months_due"], "0.00")
        self.assertEqual(calc["amount"], "0.00")

    def test_real_service_still_has_a_figure(self):
        employee = self._employee(code="E994", basic="30000", insured=False, insurance_wage="0", hire="2019-01-01")
        employee.birth_date = datetime.date(1960, 1, 1)
        employee.save(update_fields=("birth_date",))
        calc = end_of_service_amount(employee, end_date=MONTH_END, salary=Decimal("30000"))
        self.assertGreater(Decimal(calc["amount"]), Decimal("0"))
