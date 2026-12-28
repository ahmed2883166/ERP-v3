"""٢٨/١٢ — تسوية الباقات المنتهية من الشاشة (المسار الجماعي).

خدمة التسوية وأمر الإدارة موجودين ومُختبَرين (`tests_dec27_package_expiry_policy`)
— اللي كان ناقص هو مسار تناديه الشاشة. التست يثبّت: التسوية الجماعية تُسوّي
كل باقة منتهية بمتبقٍّ للشركة، تصفّر 2145 وتعترف على 4315، تسجّل من نفّذها،
وإعادة التشغيل لا تُرحّل قيدًا ثانيًا.
"""

import datetime
from decimal import Decimal

from accounting.models import JournalEntry, JournalLine
from audit.models import AuditLog

from .models import PatientPackage
from .tests import MedicalBase


def gl(company, code):
    rows = JournalLine.objects.filter(entry__company=company, account__code=code)
    debit = sum((row.debit for row in rows), Decimal("0"))
    credit = sum((row.credit for row in rows), Decimal("0"))
    return (debit - credit).quantize(Decimal("0.01"))


class BulkSettleExpiredEndpointTests(MedicalBase):
    def _expired_sale(self):
        resp = self.client.post(
            "/api/medical/packages/",
            {"name": "باقة 10 زيارات", "visits_included": 10, "price": "10000", "validity_days": 90},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        today = datetime.date.fromisoformat(str(self.today))
        purchase = today - datetime.timedelta(days=120)
        resp = self.client.post(
            "/api/medical/patient-packages/",
            {
                "branch": self.branch.pk,
                "patient": self.patient["id"],
                "package": resp.data["id"],
                "treasury_account": self.cash.pk,
                "purchase_date": str(purchase),
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return PatientPackage.objects.get(pk=resp.data["id"])

    def _settle(self):
        return self.client.post("/api/medical/patient-packages/settle-expired-packages/", {}, format="json")

    def test_settles_every_expired_package_and_posts_the_entry(self):
        sale = self._expired_sale()
        self.assertEqual(gl(self.company, "2145"), Decimal("-10000.00"))

        resp = self._settle()

        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["settled"], 1)
        self.assertEqual(resp.data["ids"], [sale.pk])
        sale.refresh_from_db()
        self.assertEqual(sale.status, PatientPackage.Status.EXPIRED)
        self.assertEqual(gl(self.company, "2145"), Decimal("0.00"), "الالتزام يتصفّر")
        self.assertEqual(gl(self.company, "4315"), Decimal("-10000.00"), "المتبقي إيراد على 4315 وحده")
        # من نفّذ التسوية يُسجَّل في التدقيق (أمر الإدارة يتركه بلا مستخدم).
        log = AuditLog.objects.get(resource_type="patient_package", action="settle_expired", object_id=sale.pk)
        self.assertEqual(log.user, self.user)
        self.assertEqual(log.details["mode"], "revenue")

    def test_running_twice_posts_one_entry_only(self):
        self._expired_sale()
        self.assertEqual(self._settle().data["settled"], 1)
        entries = JournalEntry.objects.filter(company=self.company, source_type="patient_package_expiry").count()
        second = self._settle()
        self.assertEqual(second.data["settled"], 0, "إعادة التشغيل لا تجد باقة تستحق")
        self.assertEqual(
            JournalEntry.objects.filter(company=self.company, source_type="patient_package_expiry").count(),
            entries,
            "لا قيد ثانٍ عند إعادة التشغيل",
        )
