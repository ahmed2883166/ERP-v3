"""دفعة ١٤ ديسمبر — النقل: لقطات البوليصة بعد التسليم، ونقل الرحلة بين الفروع.

١٠. تعديل ملحوظات بوليصة مسلَّمة كان يعيد حساب الاحتجاز من اتفاقية صاحب
    العربية النشطة اليوم (450 صار 1,800) بلا مستند. البوليصة بعد التسليم
    مستند مغلق: بياناتها المالية ولقطات احتجازها لا تتغيّر.
١١. نقل رحلة عليها مصروفات مرحّلة إلى فرع آخر كان يفصل الإيراد (فرع
    جديد) عن المصروف (قيد على الفرع القديم).
"""

from decimal import Decimal

from core.models import Branch
from logistics.models import OwnerAgreement, Trip, TripExpense, Waybill
from logistics.tests import LogisticsBase
from accounting.services import get_account
from treasury.models import TreasuryAccount


class DeliveredWaybillSnapshotTests(LogisticsBase):
    def _agreement(self, fixed):
        agreement, _ = OwnerAgreement.objects.update_or_create(
            owner=self.owner,
            defaults={
                "company": self.company,
                "withholding_type": OwnerAgreement.WithholdingType.INSURANCE,
                "withholding_fixed": Decimal(fixed),
                "is_active": True,
            },
        )
        return agreement

    def test_editing_notes_after_delivery_keeps_withholding_snapshot(self):
        self._agreement("450")
        self.route_price()
        wb = self.waybill()
        delivered = self.deliver(wb["id"])
        self.assertEqual(Decimal(delivered["withholding_amount"]), Decimal("450"))

        # اتفاقية اليوم تغيّرت — الملاحظات وحدها تُعدَّل، واللقطة تبقى 450.
        self._agreement("1800")
        resp = self.client.patch(f"/api/logistics/waybills/{wb['id']}/", {"notes": "وصلت متأخرة"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        waybill = Waybill.objects.get(pk=wb["id"])
        self.assertEqual(waybill.notes, "وصلت متأخرة")
        self.assertEqual(waybill.withholding_amount, Decimal("450"))

    def test_financial_fields_locked_after_delivery(self):
        self._agreement("450")
        self.route_price()
        wb = self.waybill()
        self.deliver(wb["id"])
        before = Waybill.objects.get(pk=wb["id"]).client_price
        resp = self.client.patch(f"/api/logistics/waybills/{wb['id']}/", {"client_price": "50000"}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(Waybill.objects.get(pk=wb["id"]).client_price, before)


class TripBranchMoveTests(LogisticsBase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        from accounting.services import accounting_settings

        settings_row = accounting_settings(cls.company)
        settings_row.trip_expense_account = get_account(cls.company, "6100")
        settings_row.save(update_fields=["trip_expense_account", "updated_at"])
        cls.other_branch = Branch.objects.create(company=cls.company, name="فرع ثانٍ", is_main=False)
        cls.trip = Trip.objects.create(
            company=cls.company,
            branch=cls.branch,
            vehicle_id=cls.vehicle["id"],
            driver_id=cls.driver["id"],
            origin="القاهرة",
            destination="الإسكندرية",
            trip_date=cls.today,
            status=Trip.Status.COMPLETED,
            revenue=Decimal("10000"),
        )
        cls.cash2 = TreasuryAccount.objects.create(
            company=cls.company,
            branch=cls.branch,
            name="صندوق 2",
            kind="CASH",
            account=get_account(cls.company, "1000"),
            opening_balance=Decimal("50000"),
            current_balance=Decimal("50000"),
        )

    def setUp(self):
        super().setUp()
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.trip.refresh_from_db()

    def _expense(self):
        resp = self.client.post(
            "/api/logistics/trip-expenses/",
            {
                "trip": self.trip.pk,
                "kind": "FUEL",
                "amount": "1200",
                "expense_date": str(self.today),
                "payment_source": "TREASURY",
                "treasury_account": self.cash2.pk,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data

    def test_trip_with_posted_expenses_cannot_move_branch(self):
        self._expense()
        self.assertTrue(TripExpense.objects.filter(trip=self.trip, status=TripExpense.Status.POSTED).exists())
        resp = self.client.patch(
            f"/api/logistics/trips/{self.trip.pk}/", {"branch": self.other_branch.pk}, format="json"
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(Trip.objects.get(pk=self.trip.pk).branch_id, self.branch.pk)
