"""قيد أمر الشغل يظهر من الشاشة — بلا استعلام لكل صف.

أوامر التشغيل الفرعية: صرف الخامة يُرحَّل قيده على البند نفسه، وإنجاز
الأمر يُرحّل تحويل تكلفة الخامات من أعمال تحت التنفيذ (1240) إلى المصروف
(5000) بقيد مصدره `service_wip_transfer` ورقمه هو اللى بيفتحه المحاسب من
الشاشة. القيد مخزَّن بمصدره لا بمفتاح على الأمر، فالحقلان يُقرآن من
annotation واحد على القائمة.
"""

import datetime
from decimal import Decimal

from accounting.models import JournalEntry
from core.tests_branch_scoping import make_company
from django.test import TestCase
from services.models import ServiceOrder, ServiceWorkOrderMaterial
from services.serializers import ServiceOrderSerializer
from services.views import ServiceOrderViewSet


class ServiceOrderJournalFieldTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()

    def _order(self, title="أمر شغل"):
        return ServiceOrder.objects.create(
            company=self.company,
            branch=self.branch,
            title=title,
            description="",
            status=ServiceOrder.Status.DONE,
            priority=ServiceOrder.Priority.NORMAL,
            order_date=datetime.date.today(),
            amount="0",
        )

    def _wip_entry(self, order, number):
        return JournalEntry.objects.create(
            company=self.company,
            branch=self.branch,
            entry_date=datetime.date.today(),
            description=f"إنجاز أمر شغل — {order.title}",
            status=JournalEntry.Status.POSTED,
            source_type="service_wip_transfer",
            source_id=str(order.pk),
            number=number,
        )

    def test_order_exposes_its_wip_journal(self):
        order = self._order()
        entry = self._wip_entry(order, "JV-7001")

        data = ServiceOrderSerializer(list(ServiceOrderViewSet.queryset.filter(pk=order.pk)), many=True).data

        self.assertEqual(data[0]["journal_entry"], entry.pk)
        self.assertEqual(data[0]["journal_number"], "JV-7001")

    def test_order_without_journal_is_null(self):
        order = self._order("بلا قيد")

        data = ServiceOrderSerializer(list(ServiceOrderViewSet.queryset.filter(pk=order.pk)), many=True).data

        self.assertIsNone(data[0]["journal_entry"])
        self.assertIsNone(data[0]["journal_number"])

    def test_reopen_keeps_the_latest_journal(self):
        """إعادة الفتح تُرحّل قيدًا جديدًا بنفس المصدر — الشاشة تعرض الأحدث."""
        order = self._order()
        self._wip_entry(order, "JV-7001")
        latest = self._wip_entry(order, "JV-7002")

        data = ServiceOrderSerializer(list(ServiceOrderViewSet.queryset.filter(pk=order.pk)), many=True).data

        self.assertEqual(data[0]["journal_entry"], latest.pk)
        self.assertEqual(data[0]["journal_number"], "JV-7002")

    def test_material_exposes_issue_journal_number(self):
        order = self._order()
        entry = JournalEntry.objects.create(
            company=self.company,
            branch=self.branch,
            entry_date=datetime.date.today(),
            description="صرف خامة",
            status=JournalEntry.Status.POSTED,
            source_type="service_material_issue",
            source_id="1",
            number="JV-7003",
        )
        material = ServiceWorkOrderMaterial.objects.create(
            order=order,
            product=self._product(),
            quantity=Decimal("1"),
            unit_price=Decimal("0"),
            journal_entry=entry,
            consumed=True,
        )

        data = ServiceOrderSerializer(list(ServiceOrderViewSet.queryset.filter(pk=order.pk)), many=True).data

        row = next(m for m in data[0]["materials"] if m["id"] == material.pk)
        self.assertEqual(row["journal_entry"], entry.pk)
        self.assertEqual(row["journal_number"], "JV-7003")

    def test_material_exposes_return_journal(self):
        """الردّ الجزئي يُرحّل قيدًا مستقلًا — لازم يبان من الشاشة."""
        order = self._order()
        material = ServiceWorkOrderMaterial.objects.create(
            order=order,
            product=self._product(),
            quantity=Decimal("1"),
            unit_price=Decimal("0"),
            consumed=True,
        )
        entry = JournalEntry.objects.create(
            company=self.company,
            branch=self.branch,
            entry_date=datetime.date.today(),
            description="ردّ خامة",
            status=JournalEntry.Status.POSTED,
            source_type="service_material_return",
            source_id=str(material.pk),
            number="JV-7004",
        )

        data = ServiceOrderSerializer(list(ServiceOrderViewSet.queryset.filter(pk=order.pk)), many=True).data

        row = next(m for m in data[0]["materials"] if m["id"] == material.pk)
        self.assertEqual(row["return_journal_entry"], entry.pk)
        self.assertEqual(row["return_journal_number"], "JV-7004")

    def test_list_queries_do_not_grow_with_rows(self):
        """القياس: عدد الاستعلامات ثابت مهما زاد عدد الأوامر (مفيش N+1)."""
        for index in range(3):
            order = self._order(f"أمر {index}")
            self._wip_entry(order, f"JV-80{index:02d}")
            ServiceWorkOrderMaterial.objects.create(
                order=order,
                product=self._product(index),
                quantity=Decimal("1"),
                unit_price=Decimal("0"),
                consumed=True,
            )

        ids = list(ServiceOrder.objects.filter(company=self.company).values_list("pk", flat=True))
        # ٢ استعلام بس: الأوامر + بنودها (والقيدان annotation داخل نفس
        # الاستعلام) — الرقم مقيس فعليًا، وأقل من ٣ يعنى مفيش N+1 خالص.
        with self.assertNumQueries(2):
            rows = ServiceOrderSerializer(list(ServiceOrderViewSet.queryset.filter(pk__in=ids)), many=True).data
        self.assertEqual(len(rows), 3)

    def _product(self, index=0):
        from retail.models import Product

        return Product.objects.create(
            company=self.company,
            name=f"خامة {index}",
            sku=f"MAT-{index}",
        )
