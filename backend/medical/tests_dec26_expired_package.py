"""تسوية باقة منتهية الصلاحية بمتبقٍّ (بند متوسط/هيكلي — موديول الطبي).

باقة 10 زيارات بـ10,000 بصلاحية 90 يومًا، استُهلكت 3 زيارات (3,000 إيراد)،
ثم انتهت بمتبقٍّ 7,000 على 2145. الاستهلاك بعد الانتهاء مرفوض بحق، وعكس
البيع مرفوض لوجود استهلاك قائم، ولا مسار للتخلص من المتبقي — فيبقى التزامًا
أبديًا. الحل: تسوية بتاريخ بعد الانتهاء، اعترافًا بالإيراد أو ردًّا نقديًا،
والحالة تصير EXPIRED.
"""

import datetime
from decimal import Decimal

from accounting.models import JournalEntry, JournalLine

from .models import PatientPackage
from .services import (
    consume_patient_package,
    reverse_patient_package,
    settle_expired_patient_package,
)
from .tests import MedicalBase


def gl(company, code):
    rows = JournalLine.objects.filter(entry__company=company, account__code=code)
    debit = sum((row.debit for row in rows), Decimal("0"))
    credit = sum((row.credit for row in rows), Decimal("0"))
    return (debit - credit).quantize(Decimal("0.01"))


class ExpiredPackageSettlementTests(MedicalBase):
    def _expired_sale(self, price="10000"):
        resp = self.client.post(
            "/api/medical/packages/",
            {"name": "باقة 10 زيارات", "visits_included": 10, "price": price, "validity_days": 90},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        package_id = resp.data["id"]
        today = datetime.date.fromisoformat(str(self.today))
        purchase = today - datetime.timedelta(days=120)
        resp = self.client.post(
            "/api/medical/patient-packages/",
            {
                "branch": self.branch.pk,
                "patient": self.patient["id"],
                "package": package_id,
                "treasury_account": self.cash.pk,
                "purchase_date": str(purchase),
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return PatientPackage.objects.get(pk=resp.data["id"])

    def test_revenue_settlement_clears_deferred_and_expires(self):
        sale = self._expired_sale()
        for offset in range(3):
            consume_patient_package(sale, day=sale.purchase_date + datetime.timedelta(days=offset), actor=self.user)
        sale.refresh_from_db()
        self.assertEqual(sale.remaining_visits, 7)
        self.assertEqual(gl(self.company, "2145"), Decimal("-7000.00"), "المتبقي بعد 3 استهلاكات")

        settled = settle_expired_patient_package(
            sale.pk, company=self.company, mode="revenue", actor=self.user, settlement_date=self.today
        )
        self.assertEqual(settled.status, PatientPackage.Status.EXPIRED)
        self.assertEqual(gl(self.company, "2145"), Decimal("0.00"), "الالتزام يتصفّر بالتسوية")
        # سياسة M9: المتبقي إيراد مستقل على 4315، و4310 يبقى على الاستهلاك فقط.
        self.assertEqual(gl(self.company, "4310"), Decimal("-3000.00"), "3,000 استهلاك فقط")
        self.assertEqual(gl(self.company, "4315"), Decimal("-7000.00"), "7,000 اعتراف على 4315")

        with self.assertRaisesMessage(ValueError, "مسوّاة"):
            settle_expired_patient_package(
                sale.pk, company=self.company, mode="revenue", actor=self.user, settlement_date=self.today
            )

    def test_refund_settlement_returns_cash(self):
        sale = self._expired_sale()
        before = gl(self.company, "1000")
        settled = settle_expired_patient_package(
            sale.pk,
            company=self.company,
            mode="refund",
            actor=self.user,
            treasury_account=self.cash,
            settlement_date=self.today,
            confirm_negative_treasury=True,
        )
        self.assertEqual(settled.status, PatientPackage.Status.EXPIRED)
        self.assertEqual(gl(self.company, "2145"), Decimal("0.00"))
        self.assertEqual(gl(self.company, "1000") - before, Decimal("-10000.00"), "رد نقدي كامل للمتبقي")

    def test_reversed_package_cannot_be_settled(self):
        sale = self._expired_sale()
        reverse_patient_package(sale.pk, company=self.company, actor=self.user, reason="اختبار")
        with self.assertRaisesMessage(ValueError, "معكوسة"):
            settle_expired_patient_package(
                sale.pk, company=self.company, mode="revenue", actor=self.user, settlement_date=self.today
            )
        self.assertEqual(gl(self.company, "2145"), Decimal("0.00"), "لا قيد تسوية على باقة معكوسة")

    def test_package_reversal_is_tagged_as_treasury_reversal(self):
        """عكس الباقة يمرّ من مستند الخزينة: القيد العكسي موسوم treasury_reversal.

        كان يُعكس القيد بـreverse_journal مباشرة، فيبقى قيد عكس بلا وسم
        الخزينة الذي تحمله كل عكوسها — لا يُقرأ في شاشة الخزينة وتقاريرها.
        """
        sale = self._expired_sale()

        reverse_patient_package(sale.pk, company=self.company, actor=self.user, reason="اختبار")

        sale.refresh_from_db()
        self.assertTrue(
            JournalEntry.objects.filter(
                company=self.company,
                source_type="treasury_reversal",
                source_id=str(sale.treasury_transaction_id),
                status=JournalEntry.Status.POSTED,
            ).exists()
        )

    def test_already_settled_package_is_refused(self):
        sale = self._expired_sale()
        settle_expired_patient_package(
            sale.pk, company=self.company, mode="revenue", actor=self.user, settlement_date=self.today
        )
        before = gl(self.company, "2145")
        with self.assertRaisesMessage(ValueError, "مسوّاة بالفعل"):
            settle_expired_patient_package(
                sale.pk, company=self.company, mode="revenue", actor=self.user, settlement_date=self.today
            )
        self.assertEqual(gl(self.company, "2145"), before, "لا اعتراف ثانٍ بنفس المتبقي")

    def test_package_without_remaining_balance_is_refused(self):
        sale = self._expired_sale()
        for offset in range(10):
            consume_patient_package(sale, day=sale.purchase_date + datetime.timedelta(days=offset), actor=self.user)
        sale.refresh_from_db()
        self.assertEqual(sale.remaining_visits, 0)
        with self.assertRaisesMessage(ValueError, "بلا رصيد"):
            settle_expired_patient_package(
                sale.pk, company=self.company, mode="revenue", actor=self.user, settlement_date=self.today
            )

    def test_refund_without_treasury_is_refused(self):
        sale = self._expired_sale()
        with self.assertRaisesMessage(ValueError, "حساب خزينة"):
            settle_expired_patient_package(
                sale.pk, company=self.company, mode="refund", actor=self.user, settlement_date=self.today
            )
        sale.refresh_from_db()
        self.assertNotEqual(sale.status, PatientPackage.Status.EXPIRED, "لا تغيير حالة بلا خزينة")

    def test_settlement_refused_before_expiry_and_without_mode(self):
        sale = self._expired_sale()
        with self.assertRaisesMessage(ValueError, "لم تنتهِ"):
            settle_expired_patient_package(
                sale.pk,
                company=self.company,
                mode="revenue",
                actor=self.user,
                settlement_date=sale.expires_on,
            )
        with self.assertRaisesMessage(ValueError, "طريقة التسوية"):
            settle_expired_patient_package(sale.pk, company=self.company, mode="", actor=self.user)
