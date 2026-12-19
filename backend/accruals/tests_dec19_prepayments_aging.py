"""أعمار المصروفات المقدمة وفصل المتداول/غير المتداول (M-009).

المتبقي يُوزَّع على الشهور غير المستهلكة فقط: ما سيُستهلك خلال ١٢ شهرًا من
تاريخ التقرير أصل متداول، وما بعده غير متداول، والشرائح ببُعد الشهر عن اليوم.
المعكوس والمكتمل خارج الحساب.
"""

import datetime
from decimal import Decimal


from .models import Prepayment
from .services import prepayments_aging
from .tests import AccrualsTestBase


class PrepaymentsAgingTests(AccrualsTestBase):
    def test_split_current_and_non_current_with_aging_buckets(self):
        # مقدم 24 شهرًا × 1,000 يبدأ 2025-01؛ التقرير في 2025-01-15:
        # 12 شهرًا خلال سنة (متداول) و12 شهرًا بعدها (غير متداول).
        self._record_prepayment(total="24000", months=24, start="2025-01-01")
        data = prepayments_aging(self.company, today=datetime.date(2025, 1, 15))
        self.assertEqual(Decimal(data["totals"]["remaining_balance"]), Decimal("24000"))
        self.assertEqual(Decimal(data["totals"]["current_amount"]), Decimal("12000"))
        self.assertEqual(Decimal(data["totals"]["non_current_amount"]), Decimal("12000"))
        # الشرائح: 4 شهور (يناير-أبريل) في 0-3/شهر البداية، ثم 3-6، 6-12، وأكثر من 12.
        buckets = {k: Decimal(v) for k, v in data["buckets"].items()}
        self.assertEqual(sum(buckets.values()), Decimal("24000"))
        self.assertGreater(buckets["over_12"], Decimal("0"))
        # مجموع شرائح المتداول = المتداول بالظبط (حد الـ١٢ شهرًا لا يدخل 6-12).
        self.assertEqual(buckets["0_3"] + buckets["3_6"] + buckets["6_12"], Decimal(data["totals"]["current_amount"]))
        self.assertEqual(
            buckets["0_3"] + buckets["3_6"] + buckets["6_12"] + buckets["over_12"],
            Decimal(data["totals"]["remaining_balance"]),
        )
        row = data["rows"][0]
        self.assertEqual(row["months_left"], 24)
        self.assertEqual(Decimal(row["current_amount"]) + Decimal(row["non_current_amount"]), Decimal("24000"))

    def test_amortized_months_leave_the_remaining(self):
        data = self._record_prepayment(total="12000", months=12, start="2025-01-01")
        self.assertEqual(self._amortize(data["id"], 2025, 1).status_code, 201)
        report = prepayments_aging(self.company, today=datetime.date(2025, 2, 10))
        self.assertEqual(Decimal(report["totals"]["remaining_balance"]), Decimal("11000"))
        self.assertEqual(report["rows"][0]["months_left"], 11)
        # كل المتبقي داخل ١٢ شهرًا من فبراير ⇒ كله متداول.
        self.assertEqual(Decimal(report["totals"]["current_amount"]), Decimal("11000"))
        self.assertEqual(Decimal(report["totals"]["non_current_amount"]), Decimal("0"))

    def test_reversed_and_completed_are_excluded(self):
        active = self._record_prepayment(total="12000", months=12)
        gone = self._record_prepayment(total="6000", months=6, date="2025-02-01", start="2025-02-01")
        self.client.post(f"/api/accruals/prepayments/{gone['id']}/reverse/", {}, format="json")
        report = prepayments_aging(self.company, today=datetime.date(2025, 3, 1))
        ids = [row["id"] for row in report["rows"]]
        self.assertIn(active["id"], ids)
        self.assertNotIn(gone["id"], ids)
        self.assertEqual(Decimal(report["totals"]["remaining_balance"]), Decimal("12000"))
        self.assertEqual(Prepayment.objects.get(pk=gone["id"]).status, Prepayment.Status.REVERSED)

    def test_endpoint_returns_report_and_is_all_branches_only(self):
        self._record_prepayment(total="12000", months=12)
        ok = self.client.get("/api/accruals/prepayments/aging/")
        self.assertEqual(ok.status_code, 200, ok.content)
        self.assertEqual(Decimal(ok.data["totals"]["remaining_balance"]), Decimal("12000"))
        self.assertIn("buckets", ok.data)


class PrepaymentsAgingScopeTests(AccrualsTestBase):
    def test_branch_scoped_user_gets_403(self):
        from core.models import User
        from permissions.services import assign_role, seed_default_roles
        from rest_framework.test import APIClient

        self._record_prepayment(total="12000", months=12)
        roles = seed_default_roles(self.company)
        branch = self.company.branches.filter(is_main=True).first()
        scoped = User.objects.create_user(
            username="acc_aging", password="x", role=User.Role.ACCOUNTANT, company=self.company, branch=branch
        )
        assign_role(scoped, roles["accountant"], self.company, branch)
        client = APIClient()
        client.force_authenticate(user=scoped)
        self.assertEqual(client.get("/api/accruals/prepayments/").status_code, 200)
        self.assertEqual(client.get("/api/accruals/prepayments/aging/").status_code, 403)
