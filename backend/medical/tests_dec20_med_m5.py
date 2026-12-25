"""MED-M5 (متوسط): ذمم تأمين افتتاحية يتيمة على 1120.

قبل الإصلاح: القيد الافتتاحي العام كان يقبل 1120 (حساب رقابي) بلا أي
تفصيل، فرصيد 3,000 على شركات التأمين قعد خمس سنوات بلا مريض ولا مطالبة
ولا مسار تحصيل. الآن: 1120 مستبعد من الافتتاحي العام، ورصيده السابق
يُدخل من «ذمم التأمين الافتتاحية» مربوطًا بمريض وشركة تأمين، مدين 1120 /
دائن 3100.
"""

import datetime
from decimal import Decimal

from accounting.services import get_account
from accounting.opening import post_opening_entry
from medical.models import InsuranceOpeningReceivable, Patient

from .tests import MedicalBase, journal_lines


class InsuranceOpeningReceivableTests(MedicalBase):
    def setUp(self):
        super().setUp()
        self.patient_obj = Patient.objects.get(pk=self.patient["id"])
        self.today_d = datetime.date.today()

    def _create(self, **overrides):
        payload = {
            "branch": self.branch.pk,
            "patient": self.patient_obj.pk,
            "insurance_company": "شركة التأمين الأهلية",
            "policy_number": "POL-1",
            "amount": "3000",
            "as_of_date": str(self.today_d),
        }
        payload.update(overrides)
        return self.client.post("/api/medical/insurance-opening-receivables/", payload, format="json")

    def test_creating_opening_receivable_posts_1120_against_3100(self):
        resp = self._create()
        self.assertEqual(resp.status_code, 201, resp.content)
        row = InsuranceOpeningReceivable.objects.get(pk=resp.data["id"])
        self.assertEqual(row.status, InsuranceOpeningReceivable.Status.POSTED)
        self.assertEqual(row.amount, Decimal("3000.00"))
        lines = journal_lines(row.journal_entry)
        self.assertEqual(lines["1120"], (Decimal("3000.00"), Decimal("0.00")))
        self.assertEqual(lines["3100"], (Decimal("0.00"), Decimal("3000.00")))

    def test_general_opening_entry_refuses_1120(self):
        with self.assertRaises(ValueError) as ctx:
            post_opening_entry(
                self.company,
                [
                    {"account": get_account(self.company, "1120"), "debit": "3000", "credit": "0"},
                    {"account": get_account(self.company, "3100"), "debit": "0", "credit": "3000"},
                ],
                datetime.date.today(),
                user=self.user,
                branch=self.branch,
            )
        self.assertIn("1120", str(ctx.exception))

    def test_duplicate_receivable_is_refused(self):
        self.assertEqual(self._create().status_code, 201)
        resp = self._create()
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(InsuranceOpeningReceivable.objects.filter(patient=self.patient_obj).count(), 1)

    def test_future_and_zero_are_refused(self):
        future = str(self.today_d + datetime.timedelta(days=5))
        self.assertEqual(self._create(as_of_date=future).status_code, 400)
        self.assertEqual(self._create(amount="0", insurance_company="أخرى").status_code, 400)

    def test_reverse_restores_1120_and_needs_a_reason(self):
        created = self._create()
        row_id = created.data["id"]
        bad = self.client.post(f"/api/medical/insurance-opening-receivables/{row_id}/reverse/", {}, format="json")
        self.assertEqual(bad.status_code, 400, bad.content)
        ok = self.client.post(
            f"/api/medical/insurance-opening-receivables/{row_id}/reverse/",
            {"reason": "رصيد مدخل بالخطأ"},
            format="json",
        )
        self.assertEqual(ok.status_code, 200, ok.content)
        row = InsuranceOpeningReceivable.objects.get(pk=row_id)
        self.assertEqual(row.status, InsuranceOpeningReceivable.Status.REVERSED)
        # العكس ألغى أثر 1120 و3100 معًا.
        self.assertEqual(journal_lines(row.journal_entry)["1120"], (Decimal("3000.00"), Decimal("0.00")))
