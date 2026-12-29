"""قيد صرف المواد وقيد المرتجع والفاقد وإفراج المحتجز تظهر من الشاشة.

المستندات دى كانت بترجّع `journal_entry` بلا رقم، فالشاشة كانت بتفتح الكارت
بلا مرجع. الحقلان يُقرآن من القيد نفسه، فـ`select_related("journal_entry")`
لازم يكون فى الـqueryset وإلا صار استعلام لكل صف.
"""

import datetime
from decimal import Decimal

from accounting.models import JournalEntry
from contracting.models import MaterialIssue, Project
from contracting.serializers import MaterialIssueSerializer
from contracting.views import MaterialIssueViewSet
from core.tests_branch_scoping import make_company
from django.test import TestCase
from retail.models import Product
from warehouses.models import Warehouse


class ContractingJournalTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.project = Project.objects.create(company=self.company, branch=self.branch, name="مشروع ١")
        self.product = Product.objects.create(company=self.company, name="مادة", sku="CM-1")
        self.warehouse = Warehouse.objects.create(company=self.company, branch=self.branch, name="مخزن", code="W-1")

    def _issue(self, number="MI-1"):
        return MaterialIssue.objects.create(
            company=self.company,
            branch=self.branch,
            project=self.project,
            product=self.product,
            warehouse=self.warehouse,
            quantity=Decimal("1"),
            issue_date=datetime.date.today(),
            status=MaterialIssue.Status.POSTED,
            number=number,
        )

    def _journal(self, issue, number):
        entry = JournalEntry.objects.create(
            company=self.company,
            branch=self.branch,
            entry_date=datetime.date.today(),
            description="صرف مواد",
            status=JournalEntry.Status.POSTED,
            source_type="material_issue",
            source_id=str(issue.pk),
            number=number,
        )
        issue.journal_entry = entry
        issue.save(update_fields=["journal_entry"])
        return entry

    def test_material_issue_exposes_journal_number(self):
        issue = self._issue()
        entry = self._journal(issue, "JV-9700")

        data = MaterialIssueSerializer(list(MaterialIssueViewSet.queryset.filter(pk=issue.pk)), many=True).data

        self.assertEqual(data[0]["journal_entry"], entry.pk)
        self.assertEqual(data[0]["journal_number"], "JV-9700")

    def test_list_queries_do_not_grow_with_rows(self):
        for index in range(3):
            issue = self._issue(f"MI-{index}")
            self._journal(issue, f"JV-98{index:02d}")

        ids = list(MaterialIssue.objects.filter(company=self.company).values_list("pk", flat=True))
        with self.assertNumQueries(1):
            rows = MaterialIssueSerializer(list(MaterialIssueViewSet.queryset.filter(pk__in=ids)), many=True).data
        self.assertEqual(len(rows), 3)
