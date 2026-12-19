"""عمود «المصدر» في شاشة القيود: التسمية العربية، الفلتر المتعدد، ورابط المستند."""

import datetime

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.journal_sources import (
    DOCUMENT_SOURCES,
    SourceDocument,
    document_type,
    resolve_source_numbers,
    source_label,
)
from accounting.models import JournalEntry
from accounting.tests import make_company


class JournalSourceColumnTests(TestCase):
    def setUp(self):
        self.company, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        today = datetime.date.today()
        for source, source_id in (
            ("sales_invoice", "1"),
            ("purchase_invoice", "2"),
            ("payroll_cycle", "3"),
            ("stock_adjustment", "4"),
            ("", ""),
            ("legacy_custom_source", "5"),
        ):
            JournalEntry.objects.create(
                company=self.company,
                entry_date=today,
                description=f"قيد {source or 'يدوي'}",
                status=JournalEntry.Status.POSTED,
                source_type=source,
                source_id=source_id,
            )

    def _rows(self, query=""):
        response = self.client.get(f"/api/accounting/journals/?company={self.company.pk}{query}")
        self.assertEqual(response.status_code, 200, response.content)
        return response.data["results"] if isinstance(response.data, dict) else response.data

    def _by_source(self, query=""):
        return {row["source_type"]: row for row in self._rows(query)}

    # --- العمود: تسمية عربية لا كود خام -----------------------------------

    def test_source_label_is_arabic_not_raw_code(self):
        rows = self._by_source()
        self.assertEqual(rows["sales_invoice"]["source_label"], "فاتورة بيع")
        self.assertEqual(rows["purchase_invoice"]["source_label"], "فاتورة شراء")
        self.assertEqual(rows["payroll_cycle"]["source_label"], "دورة مرتبات")
        self.assertEqual(rows["stock_adjustment"]["source_label"], "تسوية مخزون")

    def test_manual_entry_is_labelled_not_blank(self):
        self.assertEqual(source_label(""), "قيد يدوي")
        self.assertEqual(self._by_source()[""]["source_label"], "قيد يدوي")

    def test_unknown_source_has_no_invented_label(self):
        # نوع جديد غير مذكور: لا كود خام ولا تسمية مخترعة — الواجهة تعرض «—».
        self.assertEqual(source_label("legacy_custom_source"), "")
        self.assertEqual(self._by_source()["legacy_custom_source"]["source_label"], "")

    # --- الفلتر المتعدد ----------------------------------------------------

    def test_multi_source_filter_takes_several_types(self):
        rows = self._rows("&source_type=sales_invoice,purchase_invoice")
        self.assertEqual({row["source_type"] for row in rows}, {"sales_invoice", "purchase_invoice"})

    def test_multi_source_filter_accepts_repeated_param(self):
        rows = self._rows("&source_type=payroll_cycle&source_type=stock_adjustment")
        self.assertEqual({row["source_type"] for row in rows}, {"payroll_cycle", "stock_adjustment"})

    def test_multi_group_filter_takes_several_groups(self):
        rows = self._rows("&source_group=sales,purchases,payroll")
        self.assertEqual(
            {row["source_type"] for row in rows},
            {"sales_invoice", "purchase_invoice", "payroll_cycle"},
        )

    def test_single_group_filter_still_works(self):
        rows = self._rows("&source_group=sales")
        self.assertEqual({row["source_type"] for row in rows}, {"sales_invoice"})

    def test_unknown_group_returns_nothing(self):
        self.assertEqual(self._rows("&source_group=no_such_group"), [])

    def test_other_group_keeps_unmapped_sources(self):
        rows = self._rows("&source_group=other")
        self.assertEqual(
            {row["source_type"] for row in rows},
            {"", "legacy_custom_source"},
        )

    # --- الفلتر المتعدد: قائمة الأنواع المتاحة ----------------------------

    def test_source_groups_lists_each_type_with_label_and_count(self):
        response = self.client.get(f"/api/accounting/journals/source-groups/?company={self.company.pk}")
        self.assertEqual(response.status_code, 200, response.content)
        groups = {row["key"]: row for row in response.data["groups"]}
        sales_types = {row["value"]: row for row in groups["sales"]["types"]}
        self.assertEqual(sales_types["sales_invoice"]["label"], "فاتورة بيع")
        self.assertEqual(sales_types["sales_invoice"]["count"], 1)
        self.assertEqual(groups["sales"]["count"], 1)
        # النوع غير المعروف يظهر في «مصادر أخرى» بعدده، والقيد اليدوي كذلك.
        other_types = {row["value"] for row in groups["other"]["types"]}
        self.assertIn("legacy_custom_source", other_types)
        self.assertIn("", other_types)

    # --- رابط المستند الأصلي ----------------------------------------------

    def test_document_type_only_for_sources_with_a_document(self):
        self.assertEqual(document_type("sales_invoice"), "sales_invoice")
        self.assertEqual(document_type("purchase_invoice"), "purchase_invoice")
        self.assertEqual(document_type("payroll_cycle"), "")
        self.assertEqual(document_type(""), "")
        rows = self._by_source()
        self.assertEqual(rows["sales_invoice"]["source_document_type"], "sales_invoice")
        self.assertEqual(rows["payroll_cycle"]["source_document_type"], "")

    def test_every_document_source_points_at_an_existing_model(self):
        from django.apps import apps

        for source_type, spec in DOCUMENT_SOURCES.items():
            app_label, model_name = spec.model.split(".")
            model = apps.get_model(app_label, model_name)
            self.assertTrue(
                hasattr(model, spec.number_field),
                f"{source_type}: {spec.model} بلا حقل {spec.number_field}",
            )

    def test_source_number_is_read_from_the_document_once_per_type(self):
        # مستند بسيط (فرع) بدل فاتورة كاملة: نختبر آلية القراءة نفسها.
        from core.models import Branch

        branch = Branch.objects.create(company=self.company, name="فرع-١٢٣")
        entry = JournalEntry.objects.create(
            company=self.company,
            entry_date=datetime.date.today(),
            description="قيد مرتبط",
            status=JournalEntry.Status.POSTED,
            source_type="sales_invoice",
            source_id=str(branch.pk),
        )
        original = DOCUMENT_SOURCES["sales_invoice"]
        DOCUMENT_SOURCES["sales_invoice"] = SourceDocument("sales_invoice", "core.Branch", "name")
        try:
            with self.assertNumQueries(1):
                numbers = resolve_source_numbers([entry])
            self.assertEqual(numbers[("sales_invoice", str(branch.pk))], "فرع-١٢٣")
        finally:
            DOCUMENT_SOURCES["sales_invoice"] = original

    def test_missing_document_leaves_number_empty(self):
        numbers = resolve_source_numbers(
            [JournalEntry(company=self.company, source_type="sales_invoice", source_id="999999")]
        )
        self.assertEqual(numbers, {})

    def test_list_reads_document_numbers_for_the_whole_page(self):
        rows = self._rows()
        # بلا مستندات حقيقية: الخانة فارغة، لا رقم مخترع.
        self.assertTrue(all(row["source_number"] == "" for row in rows))
