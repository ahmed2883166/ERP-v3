"""بند ٥٥ — القيد يبان من شاشة الطبي: الباقات والسلف والروشتة.

كل عملية لها أثر محاسبي في الطبي لازم الشاشة تعرض قيدها وتفتحه:
- بيع باقة (patient_package) وتسوية باقة منتهية (patient_package_expiry)
- تخصيص سلفة (patient_advance_allocation) وفرق العملة (…_fx)
- صرف روشتة (prescription_dispense)
- استهلاك باقة (patient_package_consumption) — يُرحّل من فاتورة الزيارة

الحقل موجود في الـserializer، وعدد الاستعلامات لا يزيد بزيادة عدد الصفوف
(annotation + prefetch)، وإلا فتح الشاشة على ٢٠٠ باقة بيولّد ٤٠٠ استعلام.
"""

from django.db import connection
from django.test.utils import CaptureQueriesContext

from accounting.models import JournalEntry

from .models import PatientAdvance, PatientPackage
from .serializers import PatientAdvanceSerializer, PatientPackageSerializer
from .views import PatientAdvanceViewSet, PatientPackageViewSet

from .tests_dec24_packages_advances import PackageBase


class JournalLinkBase(PackageBase):
    def _seed_packages(self, count=4, name="باقة 10 زيارات"):
        package = self._make_package(visits=5, price="500", name=name)
        sales = [self._sell(package["id"]) for _ in range(count)]
        first = PatientPackage.objects.get(pk=sales[0]["id"])
        entry = JournalEntry.objects.create(
            company=self.company,
            branch=self.branch,
            entry_date=self.today,
            description="اعتراف بمتبقي باقة منتهية",
            status=JournalEntry.Status.POSTED,
            source_type="patient_package_expiry",
            source_id=str(first.pk),
            number=f"JV-EXP-{PatientPackage.objects.count()}",
        )
        first.status = PatientPackage.Status.EXPIRED
        first.save(update_fields=["status"])
        return sales, entry

    def _seed_advance(self):
        resp = self.client.post(
            "/api/medical/patient-advances/",
            {
                "branch": self.branch.pk,
                "patient": self.patient["id"],
                "treasury_account": self.cash.pk,
                "amount": "500",
                "advance_date": self.today,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        visit = self._make_visit()
        invoice = self._make_invoice(visit["id"], fee="300")
        self._post_invoice(invoice["id"])
        return PatientAdvance.objects.get(pk=resp.data["id"])


class PatientPackageJournalLinkTests(JournalLinkBase):
    def test_sale_and_expiry_journals_are_exposed(self):
        sales, expiry = self._seed_packages(2)
        data = PatientPackageSerializer(
            list(PatientPackageViewSet.queryset.filter(pk__in=[s["id"] for s in sales])), many=True
        ).data
        by_id = {row["id"]: row for row in data}
        sale_row = by_id[sales[0]["id"]]
        self.assertEqual(sale_row["journal_entry"], PatientPackage.objects.get(pk=sales[0]["id"]).journal_entry_id)
        self.assertTrue(sale_row["journal_number"])
        self.assertEqual(sale_row["expiry_journal_entry"], expiry.pk)
        self.assertEqual(sale_row["expiry_journal_number"], expiry.number)
        # باقة لم تُسوَّ بعد: لا قيد تسوية، والحقل null لا مفقود.
        self.assertIsNone(by_id[sales[1]["id"]]["expiry_journal_entry"])

    def test_query_count_is_flat_in_row_count(self):
        sales, _ = self._seed_packages(1)
        self.assertEqual(len(sales), 1)
        qs_one = PatientPackageViewSet.queryset.filter(pk__in=[s["id"] for s in sales])
        with CaptureQueriesContext(connection) as ctx_one:
            PatientPackageSerializer(list(qs_one), many=True).data
        sales, _ = self._seed_packages(4, name="باقة 4 صفوف")
        qs_many = PatientPackageViewSet.queryset.filter(pk__in=[s["id"] for s in sales])
        with CaptureQueriesContext(connection) as ctx_many:
            PatientPackageSerializer(list(qs_many), many=True).data
        print("packages queries 1 row:", len(ctx_one), "| 4 rows:", len(ctx_many))
        self.assertEqual(len(ctx_one), len(ctx_many))


class PatientAdvanceJournalLinkTests(JournalLinkBase):
    def test_allocation_journal_is_exposed(self):
        advance = self._seed_advance()
        row = PatientAdvanceViewSet.queryset.get(pk=advance.pk)
        data = PatientAdvanceSerializer(row).data
        self.assertEqual(len(data["allocations"]), 1)
        allocation = data["allocations"][0]
        self.assertTrue(allocation["journal_entry"])
        self.assertTrue(allocation["journal_number"])
        # لا فرق عملة على فاتورة بالجنيه: الحقل موجود بقيمة null.
        self.assertIsNone(allocation["fx_journal_entry"])

    def test_query_count_is_flat_in_allocation_count(self):
        advance = self._seed_advance()
        qs = PatientAdvanceViewSet.queryset.filter(pk=advance.pk)
        with CaptureQueriesContext(connection) as ctx:
            PatientAdvanceSerializer(list(qs), many=True).data
        print("advances queries 1 allocation:", len(ctx))
        # سقف ثابت: السلفة + المريض + الفرع + الخزينة + التخصيصات + قيودها.
        self.assertLessEqual(len(ctx), 8)


class PerRowJournalIdentityTests(JournalLinkBase):
    """الرابط لازم يجيب قيد الصف نفسه — مش قيد أول صف في الجدول.

    أخطر غلطة هنا مش حقل ناقص: صف بيفتح قيد عملية تانية، والمحاسب يبص على
    قيد مش بتاع العملية ويقتنع إنه اتقيّد.
    """

    def test_each_package_row_opens_its_own_sale_journal(self):
        sales, expiry = self._seed_packages(3, name="باقة ثلاثة صفوف")
        rows = PatientPackage.objects.filter(pk__in=[s["id"] for s in sales])
        data = PatientPackageSerializer(
            list(PatientPackageViewSet.queryset.filter(pk__in=rows.values("pk"))), many=True
        ).data
        by_id = {row["id"]: row for row in data}
        ids = [by_id[s["id"]]["journal_entry"] for s in sales]
        # كل بيع له قيده المستقل، والرابط بيطابق قيد صاحبه بالظبط.
        self.assertEqual(len(set(ids)), len(ids), f"روابط مكررة بين الصفوف: {ids}")
        for sale in sales:
            own = PatientPackage.objects.get(pk=sale["id"])
            self.assertEqual(by_id[sale["id"]]["journal_entry"], own.journal_entry_id)
        # قيد التسوية على الباقة المسوّاة وحدها، والبقية null.
        expiry_rows = {k: v["expiry_journal_entry"] for k, v in by_id.items() if v["expiry_journal_entry"]}
        self.assertEqual(expiry_rows, {sales[0]["id"]: expiry.pk})

    def test_allocation_and_fx_journals_are_two_distinct_links(self):
        advance = self._seed_advance()
        allocation = advance.allocations.order_by("id").first()
        fx = JournalEntry.objects.create(
            company=self.company,
            branch=self.branch,
            entry_date=self.today,
            description="فرق عملة محقق — تخصيص سلفة",
            status=JournalEntry.Status.POSTED,
            source_type="patient_advance_allocation_fx",
            source_id=str(allocation.pk),
            number="JV-FX-1",
        )
        row = PatientAdvanceViewSet.queryset.get(pk=advance.pk)
        data = PatientAdvanceSerializer(row).data
        line = data["allocations"][0]
        self.assertEqual(line["journal_entry"], allocation.journal_entry_id)
        self.assertEqual(line["fx_journal_entry"], fx.pk)
        self.assertNotEqual(line["journal_entry"], line["fx_journal_entry"])
        self.assertEqual(line["fx_journal_number"], "JV-FX-1")

    def test_fx_journal_belongs_to_its_own_allocation_only(self):
        # تخصيصان على سلفتين: قيد فرق العملة على الأول ما يظهرش على التاني.
        first = self._seed_advance()
        second = self._seed_advance()
        first_alloc = first.allocations.order_by("id").first()
        first_alloc_entry_id = JournalEntry.objects.create(
            company=self.company,
            branch=self.branch,
            entry_date=self.today,
            description="فرق عملة محقق — تخصيص أول",
            status=JournalEntry.Status.POSTED,
            source_type="patient_advance_allocation_fx",
            source_id=str(first_alloc.pk),
            number="JV-FX-2",
        ).pk
        data = {
            row["id"]: row
            for row in PatientAdvanceSerializer(
                list(PatientAdvanceViewSet.queryset.filter(pk__in=[first.pk, second.pk])), many=True
            ).data
        }

        def fx_map(pk):
            return {row["id"]: row["fx_journal_entry"] for row in data[pk]["allocations"]}

        # قيد فرق العملة على تخصيصه هو، وكل تخصيص تاني على null.
        self.assertEqual(fx_map(first.pk)[first_alloc.pk], first_alloc_entry_id)
        self.assertTrue(all(v is None for k, v in fx_map(second.pk).items()), fx_map(second.pk))
        self.assertTrue(all(k == first_alloc.pk or v is None for k, v in fx_map(first.pk).items()))
