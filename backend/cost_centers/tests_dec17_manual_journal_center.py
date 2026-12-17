"""إعداد «مركز التكلفة إلزامي على المصروف» يُفرض على القيد اليدوي.

الإعداد كان يفرض المركز على المستندات فقط، وقيد يدوي على 6xxx بلا مركز
كان يمرّ والإعداد مفعّل — مفتاح بلا أثر على القيود اليدوية.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_or_create_account, post_journal, seed_default_chart
from cost_centers.models import CostCenter
from core.services import create_company_with_setup
from core.testing import unique_company_name


class ManualJournalCostCenterRequirementTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
        seed_default_chart(self.company)
        self.expense = get_or_create_account(self.company, "6100")
        self.cash = get_or_create_account(self.company, "1000")
        self.center = CostCenter.objects.create(company=self.company, code="CC1", name="مركز", is_active=True)
        self.today = datetime.date.today()

    def _post(self, cost_center=None):
        return post_journal(
            company=self.company,
            entry_date=self.today,
            description="قيد يدوي",
            lines=[
                {"account": self.expense, "debit": Decimal("100"), "credit": Decimal("0"), "cost_center": cost_center},
                {"account": self.cash, "debit": Decimal("0"), "credit": Decimal("100")},
            ],
            confirm_negative_treasury=True,
        )

    def test_required_when_setting_on(self):
        self.company.require_cost_center_on_expense = True
        self.company.save(update_fields=["require_cost_center_on_expense"])
        with self.assertRaises(ValueError) as ctx:
            self._post()
        self.assertIn("مركز التكلفة مطلوب", str(ctx.exception))

    def test_passes_with_center_when_setting_on(self):
        self.company.require_cost_center_on_expense = True
        self.company.save(update_fields=["require_cost_center_on_expense"])
        entry = self._post(cost_center=self.center)
        self.assertIsNotNone(entry.pk)
        line = entry.lines.filter(account=self.expense).get()
        self.assertEqual(line.cost_center_id, self.center.pk)

    def test_passes_without_center_when_setting_off(self):
        self.company.require_cost_center_on_expense = False
        self.company.save(update_fields=["require_cost_center_on_expense"])
        entry = self._post()
        self.assertIsNotNone(entry.pk)
