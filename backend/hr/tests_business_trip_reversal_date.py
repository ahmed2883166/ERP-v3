"""عكس سلفة المهمة: يوم العكس لا تاريخ الصرف (سياسة L-003).

reverse_business_trip كانت تمرّر تاريخ صرف السلفة (تاريخ بداية المهمة)
لعكسها، بينما عكس التسوية في نفس الدالة يقع في فترة العكس:

- فتصير المرحلة الواحدة بتاريخين في الدفتر؛
- ويُصفَّر شهر الصرف صافيًا كأن الحركة لم تقع؛
- ويُرفض العكس نهائيًا بعد إقفال شهر الصرف، ولا بارامتر تاريخ يحرّكه —
  والدالة كانت تقبل entry_date وتتجاهله في هذا الفرع.
"""

import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import override_settings

from hr.models import BusinessTrip
from hr.services import pay_trip_advance, reverse_business_trip
from hr.tests import HrTestBase


@override_settings(TEST_TODAY=datetime.date(2027, 12, 31))
class TripAdvanceReversalDateTests(HrTestBase):
    def _paid_trip(self):
        self._fund()
        employee = self._employee()
        trip = BusinessTrip.objects.create(
            company=self.company,
            employee=employee,
            destination="الإسكندرية",
            start_date=datetime.date(2027, 1, 10),
            end_date=datetime.date(2027, 1, 12),
            daily_allowance=Decimal("500"),
            currency=self.company.currency,
            advance_amount=Decimal("1000"),
        )
        pay_trip_advance(trip.pk, self.cash, actor=self.user)
        return trip

    def test_advance_reversal_lands_on_the_reversal_day(self):
        """السلفة مصروفة في ١٠ يناير: عكسها يقع يوم العكس لا في يناير."""
        trip = self._paid_trip()

        reverse_business_trip(trip.pk, actor=self.user)

        trip.refresh_from_db()
        self.assertEqual(
            trip.advance_reversal_transaction.transaction_date,
            datetime.date(2027, 12, 31),
        )

    def test_explicit_reversal_date_is_used_for_the_advance(self):
        """entry_date الصريح يمشي على عكس السلفة كما يمشي على عكس التسوية."""
        trip = self._paid_trip()
        chosen = datetime.date(2027, 6, 30)

        reverse_business_trip(trip.pk, actor=self.user, entry_date=chosen)

        trip.refresh_from_db()
        self.assertEqual(trip.advance_reversal_transaction.transaction_date, chosen)

    def test_reversal_date_cannot_precede_the_advance(self):
        """عكس السلفة بتاريخ قبل صرفها مرفوض بلا أثر."""
        trip = self._paid_trip()

        with self.assertRaisesMessage(ValidationError, "لا يسبق تاريخ صرفها"):
            reverse_business_trip(trip.pk, actor=self.user, entry_date=datetime.date(2027, 1, 9))

        trip.refresh_from_db()
        self.assertEqual(trip.status, BusinessTrip.Status.ADVANCE_PAID)
        self.assertIsNone(trip.advance_reversal_transaction_id)
