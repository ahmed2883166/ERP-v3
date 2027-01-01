"""fixes23 G13: تاريخ التسوية الفعلي لإقرار القيمة المضافة،
وقفل تعديل المسودة ضد التقديم المتزامن."""

import datetime
from decimal import Decimal
from unittest import mock

from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from accounting.models import JournalEntry
from accounting.services import get_account
from core.models import Period
from tax.models import VatReturn
from tax.services import settle_vat_return
from tax.tests import make_company
from tax.views import VatReturnViewSet
from treasury.models import TreasuryAccount, TreasuryTransaction


# الساعة مثبتة على آخر مارس من السنة الحالية: التست بيسدّد إقرار يناير في
# ٢٠ فبراير، ويوم أول يناير يُرفض تاريخ الحركة كتاريخ مستقبلي.
LATE_CLOCK = datetime.date(datetime.date.today().year, 3, 31)


@override_settings(TEST_TODAY=LATE_CLOCK)
class VatSettlementDateTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.today = datetime.date.today()
        cls.cash = TreasuryAccount.objects.create(
            company=cls.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(cls.company, "1000"),
            branch=cls.branch,
            current_balance=Decimal("100000"),
        )
        cls.year = cls.today.year
        cls.jan_end = datetime.date(cls.year, 1, 31)
        cls.feb_20 = datetime.date(cls.year, 2, 20)

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _submitted_january(self, net="1400"):
        vat = VatReturn.objects.create(
            company=self.company,
            period_key=f"{self.year}-01",
            period_start=datetime.date(self.year, 1, 1),
            period_end=self.jan_end,
            status=VatReturn.Status.SUBMITTED,
            net_payable=Decimal(net),
        )
        # رصيد 2100 الذي يقابل المستحق (الإقرار هنا مصنوع بلا فواتير):
        # حارس التسوية يرفض سدادًا أو استردادًا بلا رصيد.
        from accounting.services import get_or_create_account, post_journal

        amount = Decimal(net)
        tax_line = {
            "account": get_or_create_account(self.company, "2100"),
            "debit": Decimal("0"),
            "credit": Decimal("0"),
        }
        other_line = {
            "account": get_or_create_account(self.company, "5990"),
            "debit": Decimal("0"),
            "credit": Decimal("0"),
        }
        if amount > 0:
            tax_line["credit"], other_line["debit"] = amount, amount
        else:
            tax_line["debit"], other_line["credit"] = -amount, -amount
        post_journal(
            company=self.company,
            entry_date=self.jan_end,
            description="رصيد ضريبة الإقرار — تجهيز اختبار",
            lines=[tax_line, other_line],
            check_filed_vat_period=False,
        )
        return vat

    def test_january_return_paid_feb20_recorded_feb20(self):
        vat = self._submitted_january()
        balance_before = TreasuryAccount.objects.get(pk=self.cash.pk).current_balance
        from core.confirmations import reset_negative_treasury_confirmed, set_negative_treasury_confirmed

        token = set_negative_treasury_confirmed(True)
        try:
            settle_vat_return(
                vat,
                treasury_account=self.cash,
                settlement_date=self.feb_20,
                user=self.user,
            )
        finally:
            reset_negative_treasury_confirmed(token)
        vat.refresh_from_db()
        # القيد وحركة الخزينة بتاريخ السداد الفعلي لا نهاية يناير.
        self.assertEqual(vat.settlement_entry.entry_date, self.feb_20)
        txn = TreasuryTransaction.objects.get(journal_entry=vat.settlement_entry)
        self.assertEqual(txn.transaction_date, self.feb_20)
        self.assertEqual(txn.kind, TreasuryTransaction.Kind.PAYMENT)
        self.assertEqual(txn.amount, Decimal("1400"))
        self.assertEqual(txn.counterpart_account.code, "2100")
        balance_after = TreasuryAccount.objects.get(pk=self.cash.pk).current_balance
        self.assertEqual(balance_before - balance_after, Decimal("1400"))

    def test_settlement_date_mandatory_api_and_service(self):
        vat = self._submitted_january()
        resp = self.client.post(
            f"/api/tax/vat-returns/{vat.pk}/settle/",
            {"treasury_account": self.cash.pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("تاريخ التسوية الفعلي إلزامي", resp.data["detail"])
        with self.assertRaisesMessage(ValueError, "تاريخ التسوية الفعلي إلزامي"):
            settle_vat_return(vat, treasury_account=self.cash, settlement_date=None, user=self.user)
        vat.refresh_from_db()
        self.assertIsNone(vat.settlement_entry)
        self.assertEqual(TreasuryTransaction.objects.count(), 0)

    def test_closed_settlement_period_refused_without_side_effects(self):
        vat = self._submitted_january()
        Period.objects.filter(
            fiscal_year__company=self.company,
            start_date__lte=self.feb_20,
            end_date__gte=self.feb_20,
        ).update(is_closed=True)
        balance_before = TreasuryAccount.objects.get(pk=self.cash.pk).current_balance
        with self.assertRaises(ValueError):
            settle_vat_return(
                vat,
                treasury_account=self.cash,
                settlement_date=self.feb_20,
                user=self.user,
            )
        vat.refresh_from_db()
        self.assertIsNone(vat.settlement_entry)
        self.assertEqual(JournalEntry.objects.filter(source_type="vat_settlement").count(), 0)
        self.assertEqual(TreasuryTransaction.objects.count(), 0)
        self.assertEqual(
            TreasuryAccount.objects.get(pk=self.cash.pk).current_balance,
            balance_before,
        )


class VatReturnUpdateLockTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.today = datetime.date.today()

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def test_stale_draft_object_cannot_revert_submitted_return(self):
        vat = VatReturn.objects.create(
            company=self.company,
            period_key=f"{self.today.year}-01",
            period_start=datetime.date(self.today.year, 1, 1),
            period_end=datetime.date(self.today.year, 1, 31),
            status=VatReturn.Status.DRAFT,
            net_payable=Decimal("100"),
        )
        stale = VatReturn.objects.get(pk=vat.pk)  # نسخة مسودة قديمة الحالة
        # تقديم متزامن غيّر الحالة في قاعدة البيانات بعد جلب النسخة.
        VatReturn.objects.filter(pk=vat.pk).update(
            status=VatReturn.Status.SUBMITTED,
            submitted_at=datetime.datetime.now(datetime.timezone.utc),
        )
        with mock.patch.object(VatReturnViewSet, "get_object", return_value=stale):
            resp = self.client.patch(
                f"/api/tax/vat-returns/{vat.pk}/",
                {"adjustment": "999", "adjustment_reason": "تعديل متأخر"},
                format="json",
            )
        self.assertEqual(resp.status_code, 400, resp.content)
        vat.refresh_from_db()
        self.assertEqual(vat.status, VatReturn.Status.SUBMITTED)
        self.assertEqual(vat.adjustment, Decimal("0"))
        self.assertEqual(vat.net_payable, Decimal("100"))
