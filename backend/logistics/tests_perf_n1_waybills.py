"""قياس N+1 في تقارير الشحنات وسقف عدد الاستعلامات.

الحصان هنا هو البيانات: بوليصة بلا قيود لا تمرّ على قراءات الدفتر المجمّعة
(الإيراد والتكلفة والإضافات المدفوعة)، فتست السقف ينجح لسبب غلط. لذلك كل
بوليصة في هذا الملف تُنشأ بقيد إثبات تكلفة، ونصفها بقيد دفع إضافات، وكلها
ببند إضافي — وهي نفس قراءات الدفتر التي كان التقرير يستعلمها لكل صف.
"""

import re
from collections import Counter
from decimal import Decimal

from django.db import connection
from django.test.utils import CaptureQueriesContext

from accounting.services import get_account, post_journal

from .models import Waybill
from .services import logistics_reports, shipper_collections_report, waybill_profit_report
from .tests import LogisticsBase

D = Decimal


def _norm(sql):
    return re.sub(r"\s+", " ", sql)[:110]


class WaybillLedgerData(LogisticsBase):
    """بوالص لها قيود فعلية: تكلفة (5/6) وإضافات مدفوعة (5/6) وبند إضافي."""

    def waybill_with_ledger(self, index=0, **overrides):
        data = self.waybill(**overrides)
        waybill = Waybill.objects.get(pk=data["id"])
        self.add_addition(data["id"], bearer="CLIENT", amount="100")
        cost_entry = post_journal(
            company=self.company,
            branch=self.branch,
            entry_date=self.today,
            description=f"إثبات تكلفة بوليصة {index}",
            lines=[
                {"account": get_account(self.company, "6100"), "debit": D("9000"), "credit": D("0")},
                {"account": get_account(self.company, "2100"), "debit": D("0"), "credit": D("9000")},
            ],
            created_by=self.admin,
            source_type="waybill_cost",
            source_id=str(waybill.pk),
        )
        waybill.cost_recognition_journal = cost_entry
        waybill.save(update_fields=["cost_recognition_journal"])
        if index % 2 == 0:
            post_journal(
                company=self.company,
                branch=self.branch,
                entry_date=self.today,
                description=f"دفع إضافات بوليصة {index}",
                lines=[
                    {"account": get_account(self.company, "6100"), "debit": D("100"), "credit": D("0")},
                    {"account": get_account(self.company, "1000"), "debit": D("0"), "credit": D("100")},
                ],
                created_by=self.admin,
                source_type="waybill_extras_payment",
                source_id=str(waybill.pk),
            )
        return waybill


class WaybillReportN1Measurement(WaybillLedgerData):
    def _measure(self, label, fn, detail=""):
        with CaptureQueriesContext(connection) as ctx:
            fn()
        counts = Counter(_norm(q["sql"]) for q in ctx.captured_queries)
        print(f"\n[perf] {label}: {len(ctx.captured_queries)} queries {detail}")
        for sql, n in counts.most_common(5):
            if n > 1:
                print(f"[perf]   x{n} {sql}")
        return len(ctx.captured_queries)

    def test_waybill_reports_growth(self):
        for i in range(3):
            self.waybill_with_ledger(i)
        small = {
            "logistics_reports": self._measure(
                "logistics_reports waybills=3", lambda: logistics_reports(self.company), "3 waybills"
            ),
            "waybill_profit": self._measure(
                "waybill_profit_report waybills=3", lambda: waybill_profit_report(self.company), "3 waybills"
            ),
            "shipper_collections": self._measure(
                "shipper_collections_report waybills=3",
                lambda: shipper_collections_report(self.company),
                "3 waybills",
            ),
        }
        for i in range(3, 12):
            self.waybill_with_ledger(i)
        big = {
            "logistics_reports": self._measure(
                "logistics_reports waybills=12", lambda: logistics_reports(self.company), "12 waybills"
            ),
            "waybill_profit": self._measure(
                "waybill_profit_report waybills=12", lambda: waybill_profit_report(self.company), "12 waybills"
            ),
            "shipper_collections": self._measure(
                "shipper_collections_report waybills=12",
                lambda: shipper_collections_report(self.company),
                "12 waybills",
            ),
        }
        print(f"\n[perf] growth {small} -> {big}")


class WaybillProfitQueryCeiling(WaybillLedgerData):
    """سقف عدد استعلامات تقرير ربح البوليصة: لا يتبع عدد البوالص.

    قبل الإصلاح كان ١٩ استعلامًا لثلاث بوالص و٧٣ لاثنتي عشرة (≈٦ لكل
    بوليصة: بنود الإضافات مرتين، الشركة، قيد الإضافات، وبنود كل قيد تكلفة).
    بعد تجميع قراءات الدفتر صار العدد ثابتًا.

    البيانات تحمل قيودًا فعلية — بلا قيود لا تُقرأ بنود الدفتر أصلًا فينجح
    السقف ولو رجع التقرير لمسار الصف الواحد.
    """

    WAYBILLS = 12

    def setUp(self):
        super().setUp()
        for index in range(self.WAYBILLS):
            self.waybill_with_ledger(index)

    def test_query_count_does_not_follow_waybills(self):
        with CaptureQueriesContext(connection) as ctx:
            payload = waybill_profit_report(self.company)
        rows = payload["rows"]
        # حصان صالح: الصفوف بها قيود فعلية، وإلا فالسقف لا يقيس شيئًا.
        self.assertEqual(len(rows), self.WAYBILLS)
        self.assertTrue(any(D(row["ledger_cost"]) != 0 for row in rows), [row["ledger_cost"] for row in rows])
        repeated = [f"x{n} {sql}" for sql, n in Counter(_norm(q["sql"]) for q in ctx.captured_queries).most_common(3)]
        self.assertLessEqual(
            len(ctx.captured_queries),
            6,
            f"{len(ctx.captured_queries)} استعلامًا لـ{self.WAYBILLS} بوليصة — أكثر تكرارًا: {repeated}",
        )
