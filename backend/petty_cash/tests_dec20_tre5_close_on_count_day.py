"""TRE-5: إغلاق صندوق في يوم جرده كان يفشل بخطأ تفرد قاعدة بيانات.

`close_fund` يسجّل تصفير الرصيد كـ«جرد» بتاريخ اليوم فيصطدم بقيد
`uq_petty_cash_count_fund_date` إذا اتجرد الصندوق في نفس اليوم ⇒
IntegrityError/500. الحل: عمود `kind` (count/closing) وقيد فريد على
(الصندوق، التاريخ، النوع) — «جرد ثم إقفال» هو المسار الطبيعي، و«جردان
في يوم» يبقى مرفوضًا.
"""

import datetime
from decimal import Decimal
from importlib import import_module

from django.apps import apps as django_apps

from petty_cash.models import PettyCashCount
from petty_cash.tests import PettyCashTestBase


class CloseOnCountDayTests(PettyCashTestBase):
    def _close(self, fund_id):
        return self.client.post(
            f"/api/petty_cash/funds/{fund_id}/close/", {"treasury_account": self.cash.pk}, format="json"
        )

    def test_close_succeeds_on_the_same_day_as_the_count(self):
        fund = self._create_fund()
        self._expense(fund["id"], amount="2000")
        today = str(datetime.date.today())
        count = self._count(fund["id"], "8000", date=today)
        self.assertEqual(count.status_code, 201, count.content)

        resp = self._close(fund["id"])
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], "CLOSED")
        self.assertEqual(Decimal(resp.data["current_balance"]), Decimal("0"))
        kinds = sorted(
            PettyCashCount.objects.filter(fund_id=fund["id"]).values_list("kind", flat=True)
        )
        self.assertEqual(kinds, ["closing", "count"], "سطر جرد + سطر إغلاق، بلا تكرار ولا فقد")

    def test_second_count_on_the_same_day_is_still_refused(self):
        fund = self._create_fund()
        today = str(datetime.date.today())
        self.assertEqual(self._count(fund["id"], "10000", date=today).status_code, 201)
        again = self._count(fund["id"], "9000", date=today)
        self.assertEqual(again.status_code, 400, again.content)
        self.assertIn("بالفعل", str(again.data))

    def test_closing_record_does_not_block_a_count_on_a_later_day(self):
        fund = self._create_fund()
        self._expense(fund["id"], amount="1000")
        self.assertEqual(self._close(fund["id"]).status_code, 200)
        # الصندوق مغلق: الجرد مرفوض لحالة الصندوق لا بسبب سطر الإغلاق.
        resp = self._count(fund["id"], "9000", date=str(datetime.date.today()))
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("مغلق", str(resp.data))

    def test_backfill_gives_every_old_row_the_count_kind(self):
        fund = self._create_fund()
        today = str(datetime.date.today())
        self.assertEqual(self._count(fund["id"], "10000", date=today).status_code, 201)
        record = PettyCashCount.objects.filter(fund_id=fund["id"]).first()
        # صف قديم (قبل الهجرة) بنوع فارغ.
        PettyCashCount.objects.filter(pk=record.pk).update(kind="")
        migration = import_module("petty_cash.migrations.0010_pettycashcount_kind")
        migration.backfill_kind(django_apps, None)
        record.refresh_from_db()
        self.assertEqual(record.kind, "count")
