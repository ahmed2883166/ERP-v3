"""عكس صرف نهاية الخدمة يحترم entry_date — عملية واحدة بتاريخ واحد.

`reverse_eos_settlement` في فرع «مدفوع» كانت ترحّل قبض العكس بتاريخ اليوم
وتتجاهل `entry_date`، بينما فرع عكس الترحيل في نفس الدالة يستخدمه. النتيجة:
العملية الواحدة بتاريخين في الدفتر، وعكس الصرف يقع في يوم غير اليوم المطلوب
للتصحيح — نفس العيب اللي اتصلح في عكس سلفة المهمة (L-003).
"""

import datetime
from decimal import Decimal

from django.test import override_settings

from accounting.services import get_account, seed_default_chart
from core.services import create_company_with_setup, create_fiscal_year
from core.testing import unique_company_name
from hr.models import Employee
from hr.services import (
    assign_default_components,
    create_eos_settlement,
    pay_eos_settlement,
    post_eos_settlement,
    reverse_eos_settlement,
    seed_company_hr_defaults,
)
from hr.tests import HrTestBase
from treasury.models import TreasuryAccount, TreasuryTransaction
from treasury.services import post_treasury_transaction

TERMINATION = datetime.date(2027, 1, 31)


@override_settings(TEST_TODAY=datetime.date(2027, 12, 31))
class EosPaymentReversalDateTests(HrTestBase):
    def setUp(self):
        super().setUp()
        self.eos_company = create_company_with_setup(name=unique_company_name(), currency_code="SAR", country="SA")
        seed_default_chart(self.eos_company)
        seed_company_hr_defaults(self.eos_company)
        branch = self.eos_company.branches.filter(is_main=True).first()
        create_fiscal_year(self.eos_company, 2026)
        create_fiscal_year(self.eos_company, 2027)
        self.employee = Employee.objects.create(
            company=self.eos_company,
            code="SA900",
            full_name_ar="موظف اختبار",
            branch=branch,
            hire_date=datetime.date(2024, 1, 1),
            basic_salary=Decimal("10000"),
            currency=self.eos_company.currency,
            is_insured=False,
            insurance_wage=Decimal("0"),
            is_saudi_national=True,
        )
        assign_default_components(self.employee)
        self.cash = TreasuryAccount.objects.create(
            company=self.eos_company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.eos_company, "1000"),
        )
        post_treasury_transaction(
            company=self.eos_company,
            treasury_account=self.cash,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=Decimal("1000000"),
            transaction_date=datetime.date(2026, 12, 1),
            description="تمويل الصندوق",
        )

    def test_payment_reversal_lands_on_entry_date(self):
        settlement = create_eos_settlement(
            self.employee,
            termination_date=TERMINATION,
            reason="termination",
            unused_leave_days=0,
            actor=self.user,
        )
        post_eos_settlement(settlement.pk, actor=self.user)
        settlement.refresh_from_db()
        self.assertGreater(settlement.net_amount, Decimal("0"))
        pay_eos_settlement(settlement.pk, treasury_account=self.cash, actor=self.user)
        settlement.refresh_from_db()
        self.assertEqual(settlement.status, "paid")
        payment_date = settlement.payment_transaction.transaction_date
        reversal_date = payment_date + datetime.timedelta(days=5)
        self.assertLess(reversal_date, datetime.date(2027, 12, 31))

        reverse_eos_settlement(settlement.pk, actor=self.user, entry_date=reversal_date)

        settlement.refresh_from_db()
        self.assertEqual(
            settlement.payment_reversal_transaction.transaction_date,
            reversal_date,
            "عكس الصرف لازم يقع بتاريخ العكس المطلوب لا بتاريخ اليوم",
        )
