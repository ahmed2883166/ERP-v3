"""تقديم إقرار ضريبة القيمة المضافة: تاريخ الاستحقاق تاريخ لا نص (١ يناير).

`tax_due_periods` تُرجع تواريخ ISO كنصوص، و`submit_vat_return` كانت تمرّر
`period["due_date"]` كما هو إلى `TaxFilingRecord.due_date`. الكائن في الذاكرة
يبقى نصًّا (Django يحوّل عند الحفظ فقط)، فيسقط حساب أيام التأخير
`today - due_date` بـTypeError: 500 على تقديم الإقرار في أول تقديم لكل فترة
تظهر في تقويم الاستحقاق.
"""

import datetime

from django.test import TestCase, override_settings

from alerts.models import TaxFilingRecord
from tax.services import create_vat_return, submit_vat_return
from tax.tests import make_company

PERIOD = (datetime.date(2027, 2, 1), datetime.date(2027, 2, 28))


@override_settings(TEST_TODAY=datetime.date(2027, 3, 31))
class VatSubmitDueDateTypeTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()

    def test_submit_accepts_the_calendar_due_date_as_a_date(self):
        vat_return = create_vat_return(self.company, *PERIOD, user=self.user)

        submit_vat_return(vat_return, user=self.user)

        record = TaxFilingRecord.objects.get(company=self.company, period_key=vat_return.period_key)
        self.assertIsInstance(record.due_date, datetime.date, "تاريخ الاستحقاق محفوظ كتاريخ")
        vat_return.refresh_from_db()
        self.assertEqual(vat_return.status, vat_return.Status.SUBMITTED)
        self.assertIsNotNone(vat_return.late_days, "أيام التأخير تُحسب بلا انفجار")
