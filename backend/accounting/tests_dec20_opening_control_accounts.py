"""TRE-3 — القيد الافتتاحي العام يرفض الحسابات الرقابية ذات الدفاتر الفرعية.

1020 صندوق النثريات و1160 العهد: رصيدهما الافتتاحي يُدخل من مستند
الصندوق/العهدة. إدخاله في القيد العام يترك فرقًا معلقًا في حساب الرقابة
بلا مستند يبرره، ويُرحّل الفرق كل السنوات.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.opening import opening_entry_status, post_opening_entry
from accounting.models import ChartOfAccount
from accounting.services import seed_default_chart
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import activate_core_modules


class OpeningControlAccountTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name())
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        # الحسابان الرقابيان قد لا يكونان في الشجرة الافتراضية — ننشئهما
        # كما تفعل شجرة الشركة الفعلية قبل اختبار الرفض.
        for code, name in (("1020", "صندوق النثريات"), ("1160", "العهد")):
            ChartOfAccount.objects.get_or_create(
                company=self.company, code=code, defaults={"name_ar": name, "kind": ChartOfAccount.Kind.ASSET}
            )
        self.branch = self.company.branches.filter(is_main=True).first()
        self.today = datetime.date.today()

    def _post(self, code, amount="5000"):
        return post_opening_entry(
            self.company,
            [
                {"account": code, "debit": Decimal(amount)},
                {"account": "3100", "credit": Decimal(amount)},
            ],
            self.today,
        )

    def test_petty_cash_control_account_refused(self):
        with self.assertRaises(ValueError) as ctx:
            self._post("1020")
        message = str(ctx.exception)
        self.assertIn("1020", message)
        self.assertIn("دفتر فرعي", message)

    def test_custody_control_account_refused(self):
        with self.assertRaises(ValueError) as ctx:
            self._post("1160")
        message = str(ctx.exception)
        self.assertIn("1160", message)
        self.assertIn("دفتر فرعي", message)

    def test_other_asset_accounts_still_accepted(self):
        entry = self._post("1300", "1200")
        self.assertIsNotNone(entry.pk)

    def test_status_lists_control_codes_as_excluded(self):
        status = opening_entry_status(self.company, self.branch)
        self.assertIn("1020", status["excluded_codes"])
        self.assertIn("1160", status["excluded_codes"])
