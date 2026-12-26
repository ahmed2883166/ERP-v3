"""مراجعة ١٨ ديسمبر — أحداث نقدية مستقبلية وتجمّد حزمة التأمينات.

١) صرف بتاريخ مستقبلي (سلفة أو مرتبات) كان يخرج النقد من الخزينة اليوم
   بحركة مؤرخة بعد تاريخها، فرصيد الخزينة وكشفها يخالفان الواقع.
٢) نسب وحدود التأمينات تُنسخ في مجموعة القواعد وقت بذر الشركة، فتحديث
   الحزمة القانونية لا يصل إلى الشركات القائمة بلا أي تنبيه.
"""

import datetime
from decimal import Decimal

from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from hr.models import EmployeeLoan
from hr.services import disburse_loan, insurance_pack_status
from hr.tests import HrTestBase
from treasury.models import TreasuryAccount
from hr.tests_leftovers import make_company


class FutureCashDateTests(HrTestBase):
    def _today(self):
        from core.clock import today as clock_today

        return clock_today()

    def _last_month(self):
        today = self._today()
        end = today.replace(day=1) - datetime.timedelta(days=1)
        return end.replace(day=1), end

    def test_payroll_payment_with_future_date_is_refused(self):
        self._employee(code="E970", basic="10000", insured=False, insurance_wage="0")
        self._fund("100000")
        # دورة الشهر الماضي، وتاريخ صرفها بعد اليوم — مستقبلي فعلًا مهما كان اليوم.
        period_start, period_end = self._last_month()
        cycle_id = self._cycle(
            period=(period_start, period_end),
            payment=str(self._today() + datetime.timedelta(days=5)),
        )
        self._run_cycle_to(cycle_id, "posted")
        balance_before = TreasuryAccount.objects.get(pk=self.cash.pk).current_balance
        resp = self.client.post(
            f"/api/hr/payroll-cycles/{cycle_id}/pay/", {"treasury_account": self.cash.pk}, format="json"
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("في المستقبل", str(resp.data))
        # لا حركة خزينة ولا تغيّر في الرصيد.
        self.assertEqual(TreasuryAccount.objects.get(pk=self.cash.pk).current_balance, balance_before)

    def test_loan_disbursement_with_future_date_is_refused(self):
        employee = self._employee(code="E971", basic="10000", insured=False, insurance_wage="0")
        self._fund("100000")
        loan = EmployeeLoan.objects.create(
            employee=employee,
            company=self.company,
            reference="L-FUT",
            issue_date=datetime.date(2026, 12, 1),
            principal=Decimal("6000"),
            installment_count=6,
            installment_amount=Decimal("1000"),
            outstanding_balance=Decimal("6000"),
        )
        balance_before = TreasuryAccount.objects.get(pk=self.cash.pk).current_balance
        with self.assertRaisesMessage(Exception, "في المستقبل"):
            disburse_loan(
                loan,
                self.cash,
                actor=self.user,
                disbursement_date=self._today() + datetime.timedelta(days=30),
            )
        loan.refresh_from_db()
        self.assertIsNone(loan.disbursement_transaction_id)
        self.assertEqual(TreasuryAccount.objects.get(pk=self.cash.pk).current_balance, balance_before)

    def test_loan_disbursement_today_is_still_allowed(self):
        employee = self._employee(code="E972", basic="10000", insured=False, insurance_wage="0")
        # تمويل بتاريخ ماضٍ: _fund يموّل بتاريخ 2027-01-01 فلا يظهر رصيد
        # في يوم الصرف (2026-12-18).
        from treasury.models import TreasuryTransaction
        from treasury.services import post_treasury_transaction

        post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=Decimal("100000"),
            transaction_date=datetime.date(2026, 12, 1),
            description="تمويل الصندوق",
        )
        loan = EmployeeLoan.objects.create(
            employee=employee,
            company=self.company,
            reference="L-TODAY",
            issue_date=datetime.date(2026, 12, 1),
            principal=Decimal("6000"),
            installment_count=6,
            installment_amount=Decimal("1000"),
            outstanding_balance=Decimal("6000"),
        )
        txn, installments = disburse_loan(loan, self.cash, actor=self.user)
        self.assertIsNotNone(txn.pk)
        self.assertEqual(len(installments), 6)


class InsurancePackStalenessTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company(country="EG")

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _rule_set(self):
        from hr.models import PayrollRuleSet

        return PayrollRuleSet.objects.get(company=self.company)

    # تاريخ مثبَّت داخل سنة الحزمة: الحزمة تنتهي ٣١ ديسمبر ٢٠٢٦، وبعدها
    # التنبيه يظهر بحق ويصير التست كاذبًا على نفسه.
    @override_settings(TEST_TODAY=datetime.date(2026, 12, 20))
    def test_fresh_ruleset_has_no_warning(self):
        rule_set = self._rule_set()
        status = insurance_pack_status(self.company)
        self.assertTrue(status["checked"])
        self.assertFalse(status["stale"])
        self.assertEqual(status["message"], "")
        resp = self.client.get(f"/api/hr/payroll-rule-sets/{rule_set.pk}/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["insurance_pack_warning"], "")

    def test_updated_legal_pack_raises_a_warning(self):
        """إصدار قانوني أحدث في حزمة البلد = تنبيه صريح لشركة قائمة.

        الحزمة صارت صفوفًا في قاعدة البيانات، فالإصدار الجديد يُضاف صفًّا
        مؤرَّخًا (كما يحدث فعلًا عند تغيّر أرقام التأمينات)، لا بتعديل قاموس
        في الذاكرة — التعديل في الذاكرة لم يعد يصل إلى المحرك.
        """
        from decimal import Decimal

        from countries.models import CountryPack, PackInsuranceVersion
        from countries.services import insurance_pack_version, pack_insurance_config

        rule_set = self._rule_set()
        pack = CountryPack.objects.get(version="EG-2026.1")
        row = PackInsuranceVersion.objects.create(
            pack=pack,
            valid_from=datetime.date(2027, 1, 1),
            valid_to=datetime.date(2027, 12, 31),
            confirmed=True,
            source="اختبار — إصدار قانوني أحدث",
            min_base=Decimal("2700"),
            max_base=Decimal("20000"),
            employee_rate=Decimal("11"),
            employer_rate=Decimal("18.75"),
        )
        self.addCleanup(lambda: PackInsuranceVersion.objects.filter(pk=row.pk).delete())
        # الحزمة هي المصدر فعلًا: الإصدار الساري صار الجديد.
        self.assertEqual(insurance_pack_version("EG"), "2027-01-01")
        self.assertEqual(pack_insurance_config("EG", on_date=datetime.date(2027, 3, 1))["max_base"], "20000")

        status = insurance_pack_status(self.company)
        self.assertTrue(status["stale"])
        self.assertIn("التأمينات", status["message"])
        resp = self.client.get(f"/api/hr/payroll-rule-sets/{rule_set.pk}/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertIn("التأمينات", resp.data["insurance_pack_warning"])
        # الأرقام المخزّنة لم تُمسّ: التنبيه لا يعدّل قواعد شركة قائمة.
        rule_set.refresh_from_db()
        self.assertEqual(rule_set.configuration["insurance"]["max_base"], "16700")
