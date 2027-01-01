"""تقارير بتاريخ التقرير: إلغاء لاحق لا يمحو مستندًا كان قائمًا.

العيب (امتداد إصلاح مقدمات 2140، ٣١ ديسمبر): تقرير النثريات كان يستبعد
`PettyCashFund.status=CANCELLED` وتقرير الشيكات الطبية يستبعد
`Cheque.status=CANCELLED` — والحالة «الآن». صندوق أُلغي في نوفمبر كان
يختفي من تقرير سبتمبر، وشيك مؤجل أُلغي في نوفمبر كان يختفي من تقرير
سبتمبر فيظهر المستحق كأنه لم يُسدَّد.

الإصلاح: عمود `cancelled_at` يُكتب لحظة الإلغاء، والتقرير يقارنه بتاريخ
التقرير. الفارغ (سجل قبل العمود) يُعامل كملغًى من أوله — لا تاريخ يُخترع.
"""

import datetime
from decimal import Decimal
from unittest import mock

from django.test import TestCase

from accounting.services import get_account, seed_default_chart
from cheques.models import Cheque
from cheques.services import cancel_cheque, create_cheque
from core.test_support import open_rollover_periods
from core.models import User
from core.services import create_company_with_setup, create_fiscal_year
from core.testing import unique_company_name
from hr.models import Employee
from medical.models import Patient, Visit
from medical.services import create_visit_invoice, post_visit_invoice
from modules.services import activate_core_modules
from permissions.services import assign_role, seed_default_roles
from petty_cash.services import cancel_fund_funding, create_fund
from reports.services import _medical_cheques_as_of, _petty_cash_aging_rows, medical_receivables_aging
from treasury.models import TreasuryAccount
from treasury.services import post_treasury_transaction

SEPTEMBER_END = datetime.date(2026, 9, 30)
DECEMBER_END = datetime.date(2026, 12, 31)
NOVEMBER_CANCEL = datetime.date(2026, 11, 5)
# الشيك المؤجل يُرحّل قيد استلامه يوم الإصدار، فتاريخ إصداره لا بد أن يكون
# قبل اليوم (اليوم ٣١ ديسمبر) وتاريخ استحقاقه بعده.
DECEMBER_REPORT = datetime.date(2026, 12, 10)
DECEMBER_CANCEL = datetime.date(2026, 12, 20)


def _company(name, **kwargs):
    company = create_company_with_setup(name=unique_company_name(name), currency_code="EGP", country="EG", **kwargs)
    # عبور رأس السنة: قيود ٢٠٢٦ تحتاج فترتها مفتوحة (إعداد اختبارات فقط).
    open_rollover_periods(company)
    seed_default_chart(company)
    activate_core_modules(company)
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    user = User.objects.create_user(
        username=f"u-{company.pk}", password="x", role=User.Role.ADMIN, company=company, branch=branch
    )
    assign_role(user, roles["admin"], company, branch)
    create_fiscal_year(company, 2026)
    return company, branch, user


class PettyCashCancelledAsOfTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = _company("نثريات")
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("200000"),
        )
        post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind="RECEIPT",
            amount=Decimal("200000"),
            transaction_date=datetime.date(2026, 1, 1),
            description="تمويل الخزينة",
        )
        self.custodian = Employee.objects.create(
            company=self.company,
            branch=self.branch,
            code="PC-1",
            full_name_ar="أمين",
            hire_date=datetime.date(2026, 1, 1),
            basic_salary=Decimal("10000"),
            currency=self.company.currency,
        )
        self.fund = create_fund(
            company=self.company,
            name="صندوق مكتب",
            code="PC-1",
            custodian=self.custodian,
            approved_amount=Decimal("100000"),
            initial_funding_amount=Decimal("100000"),
            funding_treasury_account=self.cash,
            funding_date=datetime.date(2026, 1, 10),
            created_by=self.user,
        )

    def _rows(self, as_of_date):
        return _petty_cash_aging_rows(self.company, as_of_date, None)

    def test_fund_cancelled_in_november_still_appears_in_september(self):
        with mock.patch("petty_cash.services.clock_today", return_value=NOVEMBER_CANCEL):
            cancel_fund_funding(self.fund, created_by=self.user)
        self.fund.refresh_from_db()
        self.assertEqual(self.fund.cancelled_at, NOVEMBER_CANCEL, "تاريخ الإلغاء يُكتب لحظة الإلغاء")

        september = self._rows(SEPTEMBER_END)
        self.assertEqual(len(september), 1, "الصندوق كان قائمًا في سبتمبر — الإلغاء في نوفمبر لا يمحوه")
        self.assertEqual(Decimal(september[0]["total"]), Decimal("100000.00"))
        self.assertEqual(self._rows(DECEMBER_END), [], "بعد الإلغاء يسقط من تقرير ديسمبر")

    def test_fund_cancelled_without_a_recorded_date_is_treated_as_cancelled_throughout(self):
        # سجل قديم: الحالة ملغاة ولا تاريخ — لا يُخترع له تاريخ.
        self.fund.status = "CANCELLED"
        self.fund.cancelled_at = None
        self.fund.save(update_fields=["status", "cancelled_at"])
        self.assertEqual(self._rows(SEPTEMBER_END), [])


class MedicalChequeCancelledAsOfTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = _company("عيادة", prevent_self_approval=False)
        self.doctor = Employee.objects.create(
            company=self.company,
            branch=self.branch,
            code="D1",
            full_name_ar="دكتور",
            hire_date=datetime.date(2026, 1, 1),
            basic_salary=Decimal("10000"),
            currency=self.company.currency,
        )
        self.patient = Patient.objects.create(company=self.company, name="مريض", insurance_coverage_pct=Decimal("0"))
        visit = Visit.objects.create(
            company=self.company,
            branch=self.branch,
            patient=self.patient,
            doctor=self.doctor,
            visit_date=datetime.date(2026, 12, 1),
        )
        self.invoice = create_visit_invoice(
            company=self.company,
            branch=self.branch,
            visit=visit,
            invoice_date=datetime.date(2026, 12, 1),
            examination_fee=Decimal("500"),
            user=self.user,
        )
        post_visit_invoice(self.invoice.pk, company=self.company, actor=self.user)
        self.invoice.refresh_from_db()
        self.bank = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="بنك",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            current_balance=Decimal("0"),
        )
        # شيك مؤجل من المريض على فاتورته: يُرحّل قيد استلامه يوم الإصدار.
        self.cheque = create_cheque(
            company=self.company,
            kind=Cheque.Kind.RECEIVED,
            cheque_number="CHQ-MED-1",
            bank_name="بنك المريض",
            amount=Decimal("500"),
            issue_date=datetime.date(2026, 12, 5),
            due_date=datetime.date(2027, 1, 5),
            treasury_account=self.bank,
            party_type=Cheque.PartyType.PATIENT,
            medical_invoice_id=self.invoice.pk,
            branch=self.branch,
            created_by=self.user,
        )

    def _patient_total(self, as_of_date):
        return Decimal(medical_receivables_aging(self.company, as_of_date)["patient_total"])

    def test_cheque_cancelled_later_still_settles_the_earlier_report(self):
        self.assertEqual(self._patient_total(DECEMBER_REPORT), Decimal("0.00"), "الشيك المؤجل سدّد الفاتورة")
        cancel_cheque(self.cheque, user=self.user, reason="أُلغي بعد الاتفاق", cancel_date=DECEMBER_CANCEL)
        self.cheque.refresh_from_db()
        self.assertEqual(self.cheque.cancelled_at, DECEMBER_CANCEL)

        self.assertEqual(
            self._patient_total(DECEMBER_REPORT),
            Decimal("0.00"),
            "الإلغاء في ٢٠ ديسمبر لا يعيد فتح ذمة ١٠ ديسمبر",
        )
        self.assertEqual(self._patient_total(DECEMBER_END), Decimal("500.00"), "بعد الإلغاء تعود الذمة قائمة")
        self.assertEqual(
            _medical_cheques_as_of(self.company, [self.invoice], DECEMBER_REPORT),
            {("PATIENT", self.invoice.pk): Decimal("500.00")},
        )
