"""عكس إعادة تصنيف فروق العملة بتاريخ صريح في فترة مقفلة: رفض لا نقل صامت.

``reverse_settled_unrealized_fx`` بتمرّر ``reversal.entry_date`` صريحًا،
فسياسة ``reverse_journal`` الجديدة ترفض الفترة المقفولة. الاختبار يثبت
الرفض في المقفولة والمرور في المفتوحة.
"""

import datetime
from decimal import Decimal

from django.test import TestCase, override_settings

from accounting.services import get_account, post_journal, seed_default_chart
from core.models import Period, User
from core.services import create_company_with_setup, create_fiscal_year
from core.testing import unique_company_name
from modules.services import activate_core_modules
from permissions.services import assign_role, seed_default_roles

from .services import reverse_settled_unrealized_fx


# السيناريو في يناير/فبراير 2027: «اليوم» مثبّت بعد آخر تاريخ فيه حتى لا
# يسبق حارس المستقبل فحصَ الفترة المقفلة فيرفض برسالة المستقبل بدل رسالة
# الإقفال المقصودة.
@override_settings(TEST_TODAY=datetime.date(2027, 2, 5))
class ClosedPeriodFxReclassReversalTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        roles = seed_default_roles(self.company)
        branch = self.company.branches.filter(is_main=True).first()
        self.user = User.objects.create_user(
            username="admin", password="x", role=User.Role.ADMIN, company=self.company, branch=branch
        )
        assign_role(self.user, roles["admin"], self.company, branch)
        create_fiscal_year(self.company, 2027)
        self.expense = get_account(self.company, "6000")
        self.payable = get_account(self.company, "2120")

    def _entry(self, day, source_type="fx_unrealized_reclass", source_id="1"):
        return post_journal(
            company=self.company,
            entry_date=day,
            description="إعادة تصنيف فروق عملة",
            lines=[
                {"account": self.expense, "debit": Decimal("100"), "credit": Decimal("0")},
                {"account": self.payable, "debit": Decimal("0"), "credit": Decimal("100")},
            ],
            source_type=source_type,
            source_id=source_id,
            created_by=self.user,
        )

    def _close_january(self):
        Period.objects.filter(
            fiscal_year__company=self.company,
            start_date__lte=datetime.date(2027, 1, 25),
            end_date__gte=datetime.date(2027, 1, 25),
        ).update(is_closed=True)

    def test_explicit_reversal_in_a_closed_period_is_refused(self):
        settlement_entry = self._entry(datetime.date(2027, 1, 10), source_type="fx_settlement", source_id="9")
        reclass = self._entry(datetime.date(2027, 1, 10), source_id=str(settlement_entry.pk))
        reversal = self._entry(datetime.date(2027, 1, 25), source_type="settlement_reversal", source_id="11")
        self._close_january()

        with self.assertRaises(ValueError) as caught:
            reverse_settled_unrealized_fx(settlement_entry, reversal, user=self.user)
        self.assertIn("مقفلة", str(caught.exception))
        reclass.refresh_from_db()
        self.assertEqual(reclass.status, "POSTED")

    def test_explicit_reversal_in_an_open_period_goes_through(self):
        settlement_entry = self._entry(datetime.date(2027, 1, 10), source_type="fx_settlement", source_id="9")
        reclass = self._entry(datetime.date(2027, 1, 10), source_id=str(settlement_entry.pk))
        reversal = self._entry(datetime.date(2027, 2, 5), source_type="settlement_reversal", source_id="11")

        reverse_settled_unrealized_fx(settlement_entry, reversal, user=self.user)
        reclass.refresh_from_db()
        self.assertEqual(reclass.status, "REVERSED")
