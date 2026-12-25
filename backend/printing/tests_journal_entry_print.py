"""ورقة طباعة قيد اليومية — الشكل والحدود، بلا قاعدة بيانات.

القيد هو المستند الوحيد من قائمة «قوالب الطباعة» الذي لم يكن له ورقة
(فاتورة البيع/الشراء، المرتجع، سند القبض، سند الصرف كلها كانت تبني ورقتها
في printing/documents.py). الاختبار يثبّت شكل الورقة نفسه: أعمدة ثابتة
بطول واحد مع عرضها، وأعمدة الأرقام داخل حدودها، وإجماليان متساويان،
والمبلغ بالحروف للقيد المتوازن وحده.

SimpleTestCase بلا قاعدة بيانات: الباني يقرأ حقول كائنات جاهزة، فالكائنات
الوهمية تكفي وتُشغّل الاختبار في أي بيئة.
"""

from datetime import date
from decimal import Decimal
from types import SimpleNamespace

from django.test import SimpleTestCase

from .documents import DOCUMENTS, build_journal_entry

CURRENCY = SimpleNamespace(code="EGP", name_ar="جنيه مصري", symbol="ج.م")


def company():
    return SimpleNamespace(
        name="شركة النور",
        name_en="Al Nour",
        tax_number="123-456-789",
        phone="040-333-4455",
        email="info@example.com",
        address="طنطا",
        logo=None,
        country="EG",
        currency=CURRENCY,
        currency_id=1,
    )


def branch():
    return SimpleNamespace(name="الفرع الرئيسي", address="شارع البحر", phone="040-111-2222")


def line(code, name, debit="0", credit="0", description="", center=None, partner=""):
    return SimpleNamespace(
        account=SimpleNamespace(code=code, name=name),
        debit=Decimal(debit),
        credit=Decimal(credit),
        cost_center=center,
        description=description,
        # الجدول الحقيقي بيعرض اسم طرف السطر من `JournalLine.partner_name`
        # (خاصية على الموديل). البديل الوهمي لازم يحمل نفس الخاصية، وإلا
        # بقى الورقة بتقرأ خاصية مش موجودة.
        partner_name=partner,
    )


def entry(lines, *, number="JE-0001", status="مرحّل", source_type="", currency_id=None, created_by=None):
    return SimpleNamespace(
        display_number=number,
        entry_date=date(2026, 12, 1),
        description="قيد افتتاحي",
        get_status_display=lambda: status,
        source_type=source_type,
        reversal_of_id=None,
        reversal_of=None,
        currency_id=currency_id,
        currency=CURRENCY,
        exchange_rate=Decimal("1"),
        created_by=created_by,
        branch=branch(),
        lines=SimpleNamespace(all=lambda: list(lines)),
    )


BALANCED_LINES = [
    line("1000", "النقدية بالخزينة", debit="50000.00", description="رصيد افتتاحي"),
    line("3100", "رأس المال", credit="50000.00"),
]


class JournalEntrySheetShapeTests(SimpleTestCase):
    def test_sheet_carries_number_date_and_totals(self):
        doc = build_journal_entry(entry(BALANCED_LINES), company(), "classic")

        self.assertEqual(doc["doc_type"], "journal_entry")
        self.assertIn("JE-0001", doc["title"])
        labels = [row["label"] for row in doc["meta"]]
        self.assertIn("التاريخ", labels)
        self.assertIn("الحالة", labels)
        self.assertEqual(doc["meta"][0]["value"], "01/12/2026")
        self.assertEqual(doc["branch"]["name"], "الفرع الرئيسي")
        self.assertEqual(doc["company"]["name"], "شركة النور")

        totals = {row["label"]: row["value"] for row in doc["totals"]}
        self.assertEqual(totals["إجمالي المدين"], "50,000.00")
        self.assertEqual(totals["إجمالي الدائن"], "50,000.00")
        self.assertTrue(all(row["strong"] for row in doc["totals"]))

    def test_rows_show_account_code_and_both_sides(self):
        doc = build_journal_entry(entry(BALANCED_LINES), company(), "classic")

        self.assertEqual(doc["columns"], ["الحساب", "مدين", "دائن", "مركز التكلفة", "البيان"])
        self.assertEqual(len(doc["rows"]), 2)
        self.assertEqual(doc["rows"][0]["cells"][0], "1000 — النقدية بالخزينة")
        self.assertEqual(doc["rows"][0]["cells"][1], "50,000.00")
        self.assertEqual(doc["rows"][0]["cells"][2], "0.00")
        self.assertEqual(doc["rows"][1]["cells"][2], "50,000.00")

    def test_columns_widths_and_numeric_indexes_agree(self):
        """الجدول ثابت الأعمدة: عرض لكل عمود، وأرقام داخل حدود الأعمدة."""
        doc = build_journal_entry(entry(BALANCED_LINES), company(), "classic")

        self.assertEqual(len(doc["column_widths"]), len(doc["columns"]))
        self.assertEqual(sum(doc["column_widths"]), 100)
        for index in doc["numeric_columns"]:
            self.assertLess(index, len(doc["columns"]))
        # عمودا مدين ودائن هما الرقمان على الورقة.
        self.assertEqual(doc["numeric_columns"], [1, 2])

    def test_balanced_entry_prints_amount_in_words(self):
        doc = build_journal_entry(entry(BALANCED_LINES), company(), "classic")
        self.assertTrue(doc["amount_in_words"].startswith("فقط"))
        self.assertIn("جنيه", doc["amount_in_words"])

    def test_unbalanced_draft_has_no_amount_in_words(self):
        """مسودة غير متوازنة لا مبلغ واحد لها يُكتب بالحروف."""
        lines = [
            line("1000", "النقدية بالخزينة", debit="100.00"),
            line("3100", "رأس المال", credit="60.00"),
        ]
        doc = build_journal_entry(entry(lines, status="مسودة"), company(), "classic")

        self.assertEqual(doc["amount_in_words"], "")
        totals = {row["label"]: row["value"] for row in doc["totals"]}
        self.assertEqual(totals["إجمالي المدين"], "100.00")
        self.assertEqual(totals["إجمالي الدائن"], "60.00")

    def test_entry_has_no_einvoice_qr(self):
        """القيد ليس مستندًا ضريبيًا صادرًا: لا رمز QR عليه."""
        doc = build_journal_entry(entry(BALANCED_LINES), company(), "classic")
        self.assertEqual(doc["qr_svg"], "")

    def test_source_and_creator_are_printed(self):
        doc = build_journal_entry(
            entry(
                BALANCED_LINES,
                source_type="sales_invoice",
                created_by=SimpleNamespace(full_name="أحمد حسن", username="ahmed"),
            ),
            company(),
            "classic",
        )
        meta = {row["label"]: row["value"] for row in doc["meta"]}
        self.assertTrue(meta["المصدر"])
        self.assertEqual(meta["أنشأه"], "أحمد حسن")

    def test_manual_entry_is_labelled_manual(self):
        doc = build_journal_entry(entry(BALANCED_LINES), company(), "classic")
        meta = {row["label"]: row["value"] for row in doc["meta"]}
        self.assertEqual(meta["المصدر"], "قيد يدوي")

    def test_cost_center_is_printed_when_present(self):
        lines = [
            line("5000", "مصروف إيجار", debit="500.00", center=SimpleNamespace(code="CC-01", name="فرع طنطا")),
            line("1000", "النقدية بالخزينة", credit="500.00"),
        ]
        doc = build_journal_entry(entry(lines), company(), "classic")
        self.assertEqual(doc["rows"][0]["cells"][3], "CC-01 — فرع طنطا")
        self.assertEqual(doc["rows"][1]["cells"][3], "")

    def test_empty_description_cell_is_blank_not_dash(self):
        """خانة بيان السطر الفارغة تبقى فارغة: الشرطة في كل سطر تشوّش الورقة."""
        doc = build_journal_entry(entry(BALANCED_LINES), company(), "classic")
        self.assertEqual(doc["rows"][1]["cells"][4], "")


class JournalEntryRegistryTests(SimpleTestCase):
    def test_registered_as_printable_document(self):
        spec = DOCUMENTS["journal_entry"]
        self.assertEqual(spec.label, "قيد يومية")
        self.assertEqual(spec.model_path, "accounting.JournalEntry")
        # القيد يُطبع بصلاحية عرض المحاسبة ونطاق فرعه.
        self.assertEqual(spec.permission, ("accounting", "view"))
        self.assertEqual(spec.branch_path, "branch")
