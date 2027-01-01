"""هـ١٢ — غرامة تأخير تقديم إقرار القيمة المضافة.

الغرامة تُقيَّم لحظة التقديم مقابل تاريخ الاستحقاق: أيام التأخير تُحفظ
دائمًا، والغرامة = مبلغ ثابت + نسبة من الضريبة المستحقة لكل شهر تأخير أو
جزء منه بقيم سياسة الشركة. بلا سياسة أو بقيم صفر لا غرامة. وربط الحسابات
ناقص يمنع تقييد غرامة مستحقة (ولا يُنشأ حساب في الشجرة تلقائيًا).
"""

import datetime
from decimal import Decimal

from django.test import TestCase, override_settings

from accounting.models import ChartOfAccount
from accounting.services import effective_journal_lines
from purchasing.tests import make_company
from rest_framework.test import APIClient
from tax.models import VatFilingPenaltyPolicy, VatReturn
from tax.services import _assess_late_filing_penalty, clock_today, submit_vat_return


def _account(company, code, name, kind):
    return ChartOfAccount.objects.get_or_create(company=company, code=code, defaults={"name_ar": name, "kind": kind})[0]


# الساعة مثبتة على آخر ٢٠٢٦: التستات بتبني إقرارات بتاريخ اليوم − ٥ و− ٣٠
# يومًا وتقارن التأخير مقابل استحقاق period_end + ١٥ يومًا. يوم أول يناير
# بتقع الفترتان في ديسمبر، فيختلّ أيّهما متأخر وأيّهما في الموعد.
@override_settings(TEST_TODAY=datetime.date(2026, 12, 31))
class VatFilingPenaltyTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()

    def _return(self, days_ago):
        end = clock_today() - datetime.timedelta(days=days_ago)
        return VatReturn.objects.create(
            company=self.company,
            period_key=end.strftime("%Y-%m"),
            period_start=end.replace(day=1),
            period_end=end,
        )

    def _policy(self, *, fixed="500", percent="2", with_accounts=True):
        return VatFilingPenaltyPolicy.objects.create(
            company=self.company,
            fixed_amount=Decimal(fixed),
            percent_per_month=Decimal(percent),
            expense_account=_account(self.company, "6350", "غرامات تأخير", ChartOfAccount.Kind.EXPENSE)
            if with_accounts
            else None,
            payable_account=_account(self.company, "2240", "غرامات مستحقة للمصلحة", ChartOfAccount.Kind.LIABILITY)
            if with_accounts
            else None,
        )

    def _gl(self, code):
        lines = effective_journal_lines(self.company).filter(account__code=code)
        return sum((row.debit - row.credit for row in lines), Decimal("0"))

    def test_on_time_filing_has_no_penalty(self):
        vat_return = self._return(days_ago=5)
        self._policy()
        submit_vat_return(vat_return, user=self.user)
        vat_return.refresh_from_db()
        self.assertEqual(vat_return.late_days, 0)
        self.assertEqual(vat_return.late_penalty, Decimal("0"))
        self.assertIsNone(vat_return.penalty_entry_id)
        self.assertEqual(self._gl("6350"), Decimal("0"))

    def test_late_filing_without_policy_records_days_only(self):
        vat_return = self._return(days_ago=30)
        submit_vat_return(vat_return, user=self.user)
        vat_return.refresh_from_db()
        self.assertGreater(vat_return.late_days, 0)
        self.assertEqual(vat_return.late_penalty, Decimal("0"))

    def test_late_filing_with_policy_posts_penalty(self):
        vat_return = self._return(days_ago=30)
        self._policy(fixed="500", percent="2")
        submit_vat_return(vat_return, user=self.user)
        vat_return.refresh_from_db()
        self.assertGreater(vat_return.late_days, 0)
        self.assertEqual(vat_return.late_penalty, Decimal("500.00"))
        self.assertEqual(self._gl("6350"), Decimal("500.00"))
        self.assertEqual(self._gl("2240"), Decimal("-500.00"))
        self.assertIsNotNone(vat_return.penalty_entry_id)

    def test_missing_mapping_refuses_submission(self):
        vat_return = self._return(days_ago=30)
        self._policy(with_accounts=False)
        with self.assertRaisesMessage(ValueError, "ربط حسابات غرامة تأخير الإقرار ناقص"):
            submit_vat_return(vat_return, user=self.user)
        vat_return.refresh_from_db()
        self.assertEqual(vat_return.status, VatReturn.Status.DRAFT)
        self.assertEqual(self._gl("6350"), Decimal("0"))

    def test_resubmission_does_not_double_penalty(self):
        vat_return = self._return(days_ago=30)
        self._policy()
        submit_vat_return(vat_return, user=self.user)
        with self.assertRaisesMessage(ValueError, "مقدَّم بالفعل"):
            submit_vat_return(vat_return, user=self.user)
        self.assertEqual(self._gl("6350"), Decimal("500.00"))

    def test_percent_applies_to_tax_due_per_month(self):
        vat_return = self._return(days_ago=70)
        vat_return.net_payable = Decimal("1000")
        self._policy(fixed="500", percent="2")
        days_late, penalty = _assess_late_filing_penalty(
            vat_return, clock_today() - datetime.timedelta(days=45), user=self.user
        )
        self.assertEqual(days_late, 45)
        # شهران تأخير (٤٥ يومًا = شهر وجزء) ⇒ ٥٠٠ + ١٠٠٠ × ٢٪ × ٢
        self.assertEqual(penalty, Decimal("540.00"))


class VatFilingPenaltyPolicyApiTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.user.is_superuser = True
        self.user.save(update_fields=["is_superuser"])
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def test_get_without_policy_returns_zeros(self):
        response = self.client.get("/api/tax/vat-filing-penalty-policy/")
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()["fixed_amount"], "0.00")
        self.assertEqual(response.json()["percent_per_month"], "0.000")

    def test_put_saves_policy(self):
        expense = _account(self.company, "6350", "غرامات تأخير", ChartOfAccount.Kind.EXPENSE)
        payable = _account(self.company, "2240", "غرامات مستحقة للمصلحة", ChartOfAccount.Kind.LIABILITY)
        response = self.client.put(
            "/api/tax/vat-filing-penalty-policy/",
            {
                "fixed_amount": "750",
                "percent_per_month": "1.5",
                "expense_account": expense.pk,
                "payable_account": payable.pk,
            },
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.content)
        policy = VatFilingPenaltyPolicy.objects.get(company=self.company)
        self.assertEqual(policy.fixed_amount, Decimal("750"))
        self.assertEqual(policy.percent_per_month, Decimal("1.5"))
        # التحديث الثاني يعدّل نفس الصف لا ينشئ ثانيًا.
        again = self.client.put("/api/tax/vat-filing-penalty-policy/", {"fixed_amount": "800"}, format="json")
        self.assertEqual(again.status_code, 200, again.content)
        self.assertEqual(VatFilingPenaltyPolicy.objects.filter(company=self.company).count(), 1)
        self.assertEqual(VatFilingPenaltyPolicy.objects.get(company=self.company).fixed_amount, Decimal("800"))
