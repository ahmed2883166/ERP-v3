"""CF-01 على مستوى الواجهة: القيد اليدوي لا ينتحل مصدرًا نظاميًا.

المصدر يُضبط في الخادم (فارغ للقيد اليدوي)، فلا يمرّ قيد داخل فترة
إقرار قيمة مضافة مقدَّم بوسم closing/revaluation/vat_settlement، ولا
يُستبعد قيد يدوي من قائمة الدخل أو من فحص الرصيد السالب للخزينة.

على الكود قبل fixes36 (61a4040) يفشل الاختباران: الطلب يقبل
source_type فيُرحَّل القيد داخل الفترة المقدَّمة، ويُخزَّن المصدر كما أرسله العميل.
"""

import calendar
import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import JournalEntry
from accounting.services import get_account
from accounting.tests import make_company
from reports.services import income_statement
from tax.models import VatReturn


class Cf01ManualSourceTests(TestCase):
    def setUp(self):
        self.company, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.today = datetime.date.today()
        self.month_start = self.today.replace(day=1)
        last_day = calendar.monthrange(self.today.year, self.today.month)[1]
        self.month_end = self.today.replace(day=last_day)
        self.cash = get_account(self.company, "1000")
        self.revenue = get_account(self.company, "4000")

    def _body(self, day, **extra):
        return {
            "company": self.company.pk,
            "entry_date": str(day),
            "description": "قيد يدوي",
            "lines": [
                {"account": self.cash.pk, "debit": "5000", "credit": "0"},
                {"account": self.revenue.pk, "debit": "0", "credit": "5000"},
            ],
            **extra,
        }

    def test_manual_entry_cannot_bypass_filed_vat_period(self):
        """لا مصدر نظامي من العميل: القيد اليدوي داخل فترة مقدَّمة مرفوض دائمًا."""
        VatReturn.objects.create(
            company=self.company,
            period_key=f"{self.today:%Y-%m}",
            period_start=self.month_start,
            period_end=self.month_end,
            status=VatReturn.Status.SUBMITTED,
        )
        for source in ("closing", "revaluation", "vat_settlement", "fiscal_year", "opening_entry", ""):
            with self.subTest(source_type=source):
                resp = self.client.post(
                    "/api/accounting/journals/",
                    self._body(self.today, source_type=source, source_id="999"),
                    format="json",
                )
                self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(JournalEntry.objects.filter(company=self.company).count(), 0)

    def test_manual_entry_source_is_set_by_the_server(self):
        """المصدر يضبطه الخادم: الحقل غير مقبول من الطلب، والقيد يُرحَّل بمصدر فارغ."""
        outside = self.month_start - datetime.timedelta(days=1)
        refused = self.client.post(
            "/api/accounting/journals/",
            self._body(outside, source_type="closing", source_id="999"),
            format="json",
        )
        self.assertEqual(refused.status_code, 400, refused.content)

        resp = self.client.post("/api/accounting/journals/", self._body(outside), format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        entry = JournalEntry.objects.get(pk=resp.data["id"])
        self.assertEqual(entry.source_type, "")
        self.assertEqual(entry.source_id, "")
        # ولا يُستبعد من قائمة الدخل كقيد إقفال.
        report = income_statement(self.company, outside, outside)
        self.assertEqual(Decimal(str(report["revenue"])), Decimal("5000.00"))
