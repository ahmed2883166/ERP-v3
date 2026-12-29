"""سياسة انتهاء الباقة على مستوى الشركة (قرار محاسبة ٢٧ ديسمبر).

الافتراضي `revenue`: متبقي الباقة المنتهية يُعترف به إيرادًا على حساب مستقل
«إيرادات باقات منتهية» (4315) ويُصفَّر الالتزام 2145 — لا يُخلط بإيراد الخدمة
(4310) حتى يظهر بندًا منفصلًا في قائمة الدخل. و`none`: لا قيد، يبقى التزامًا
حتى قرار يدوي. الرد النقدي ليس سياسة تلقائية أبدًا.
"""

import datetime
from decimal import Decimal
from io import StringIO
from unittest import mock

from django.core.management import call_command

from accounting.models import JournalEntry, JournalLine

from .models import PatientPackage
from .services import consume_patient_package, medical_settings, settle_expired_packages_by_policy
from .tests import MedicalBase


def gl(company, code):
    rows = JournalLine.objects.filter(entry__company=company, account__code=code)
    debit = sum((row.debit for row in rows), Decimal("0"))
    credit = sum((row.credit for row in rows), Decimal("0"))
    return (debit - credit).quantize(Decimal("0.01"))


class PackageExpiryPolicyTests(MedicalBase):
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

    def test_default_policy_recognizes_revenue_on_dedicated_account(self):
        sale = self._expired_sale()
        for offset in range(3):
            consume_patient_package(sale, day=sale.purchase_date + datetime.timedelta(days=offset), actor=self.user)
        sale.refresh_from_db()
        self.assertEqual(gl(self.company, "2145"), Decimal("-7000.00"))

        settled = settle_expired_packages_by_policy(self.company, as_of=self.today)
        self.assertEqual(len(settled), 1)
        sale.refresh_from_db()
        self.assertEqual(sale.status, PatientPackage.Status.EXPIRED)
        self.assertEqual(gl(self.company, "2145"), Decimal("0.00"), "الالتزام يتصفّر بالاعتراف")
        self.assertEqual(gl(self.company, "4315"), Decimal("-7000.00"), "المتبقي إيراد على 4315 وحده")
        self.assertEqual(gl(self.company, "4310"), Decimal("-3000.00"), "إيراد الخدمة لا يستقبل المتبقي")

    def test_policy_none_leaves_liability_untouched(self):
        row = medical_settings(self.company)
        row.package_expiry_policy = "none"
        row.save(update_fields=["package_expiry_policy", "updated_at"])
        sale = self._expired_sale()
        sale.refresh_from_db()

        settled = settle_expired_packages_by_policy(self.company, as_of=self.today)
        self.assertEqual(settled, [], "سياسة «لا شيء» لا ترحّل قيدًا")
        sale.refresh_from_db()
        self.assertEqual(sale.status, PatientPackage.Status.ACTIVE)
        self.assertEqual(gl(self.company, "2145"), Decimal("-10000.00"), "الالتزام كما هو")
        self.assertEqual(gl(self.company, "4315"), Decimal("0.00"))
        self.assertFalse(
            JournalEntry.objects.filter(company=self.company, source_type="patient_package_expiry").exists()
        )

    def test_command_settles_with_no_arguments(self):
        # بلا أي وسيط: يمر على الشركات ويطبّق سياستها (تشغيل يدوي من الكونسول).
        sale = self._expired_sale()
        out = StringIO()
        call_command("settle_expired_packages", stdout=out)
        self.assertIn("سُوّيت 1 باقة", out.getvalue())
        sale.refresh_from_db()
        self.assertEqual(sale.status, PatientPackage.Status.EXPIRED)

    def test_command_continues_when_a_company_fails(self):
        # فشل شركة لا يُسقط التشغيل: تحذير على stderr، والأمر ينتهي بنجاح.
        self._expired_sale()
        out = StringIO()
        err = StringIO()
        with mock.patch(
            "medical.management.commands.settle_expired_packages.settle_expired_packages_by_policy",
            side_effect=RuntimeError("عطل تجريبي"),
        ):
            call_command("settle_expired_packages", stdout=out, stderr=err)
        self.assertIn("تعذّرت", err.getvalue(), "الشركة المعطلة طُبعت كتحذير")
        self.assertIn("إجمالي الباقات المسوّاة: 0", out.getvalue())
        self.assertIn("شركات تعذّرت", out.getvalue())

    def test_settings_endpoint_reads_and_updates_policy(self):
        resp = self.client.get("/api/medical/settings/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["package_expiry_policy"], "revenue", "الافتراضي اعتراف إيراد")
        resp = self.client.patch("/api/medical/settings/", {"package_expiry_policy": "none"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(medical_settings(self.company).package_expiry_policy, "none")

    def test_running_twice_posts_one_entry(self):
        sale = self._expired_sale()
        first = settle_expired_packages_by_policy(self.company, as_of=self.today)
        second = settle_expired_packages_by_policy(self.company, as_of=self.today)
        self.assertEqual(len(first), 1)
        self.assertEqual(second, [], "الباقة صارت EXPIRED فلا تُلتقط ثانية")
        self.assertEqual(
            JournalEntry.objects.filter(company=self.company, source_type="patient_package_expiry").count(),
            1,
        )
        self.assertEqual(gl(self.company, "4315"), Decimal("-10000.00"))
        sale.refresh_from_db()
        self.assertEqual(sale.status, PatientPackage.Status.EXPIRED)
