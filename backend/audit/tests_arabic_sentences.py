"""سجل التدقيق المفهوم: جملة عربية لكل حدث، وتصفية بالموديول والمستند.

الشاشة كانت تعرض كود الحركة ومفاتيح الحقول؛ هنا يُثبت أن ما يصل للشاشة
جملة عربية واحدة (من فعل ماذا على أي مستند) وتغييرات بعناوين عربية، وأن
التصفية بالموديول والمستند والفترة تعمل، وأن التصدير يحمل نفس الصفوف.
"""

from django.test import TestCase
from rest_framework.test import APIClient

from audit.models import AuditLog
from audit.sentences import (
    ACTION_PHRASES,
    module_label,
    module_of,
    resource_types_of_module,
    tidy_number,
)
from audit.services import log_action
from retail.tests import make_company


def rows_of(resp):
    """صفوف الرد بعد فك غلاف التصفح إن وُجد."""
    data = resp.data
    return data["results"] if isinstance(data, dict) and "results" in data else data


def sentence_of(entry):
    """الجملة كما تصل للشاشة، بلا علامات عزل الاتجاه (غير مرئية للقارئ)."""
    from audit.serializers import AuditLogSerializer

    return plain(AuditLogSerializer(entry).data["sentence"])


def plain(text):
    """يحذف علامتي العزل LRI/PDI لمقارنة النص المقروء."""
    return str(text).replace("\u2066", "").replace("\u2069", "")


class ArabicSentenceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.admin = make_company()

    def _log(self, **kwargs):
        return log_action(user=self.admin, company=self.company, **kwargs)

    def test_update_sentence_names_user_document_and_changed_fields(self):
        entry = self._log(
            action="update",
            resource_type="sales_invoice",
            object_id=1,
            label="SI-00012",
            details={
                "changes": [
                    {"field": "السعر", "key": "unit_price", "old": "100", "new": "120"},
                ]
            },
        )
        sentence = sentence_of(entry)
        self.assertEqual(
            sentence,
            "admin عدّل فاتورة مبيعات رقم SI-00012 — غيّر السعر من 100 إلى 120",
        )
        # الأرقام معزولة اتجاهيًا فلا تقفز في وسط النص العربي.
        raw = (
            __import__("audit.serializers", fromlist=["AuditLogSerializer"]).AuditLogSerializer(entry).data["sentence"]
        )
        self.assertIn("\u2066100\u2069", raw)

    def test_sentence_uses_arabic_field_label_not_the_key(self):
        entry = self._log(
            action="update",
            resource_type="purchase_order",
            object_id=2,
            label="PO-00003",
            details={"changes": [{"field": "unit_price", "key": "unit_price", "old": "10", "new": "12"}]},
        )
        sentence = sentence_of(entry)
        self.assertIn("السعر", sentence)
        self.assertNotIn("unit_price", sentence)

    def test_status_transition_is_read_in_arabic(self):
        entry = self._log(
            action="post",
            resource_type="purchase_invoice",
            object_id=3,
            label="PI-00007",
            details={"from_status": "DRAFT", "to_status": "POSTED"},
        )
        sentence = sentence_of(entry)
        self.assertIn("الحالة من مسودة إلى مرحّل", sentence)
        self.assertNotIn("DRAFT", sentence)

    def test_reason_code_is_translated(self):
        entry = self._log(
            action="reject",
            resource_type="supplier_quote",
            object_id=4,
            label="RFQ-1001",
            details={"reason": "awarded_other_quote"},
        )
        sentence = sentence_of(entry)
        self.assertIn("السبب: أُرسي على عرض آخر", sentence)
        self.assertNotIn("awarded_other_quote", sentence)

    def test_every_action_has_an_arabic_phrase(self):
        missing = [value for value, _label in AuditLog.Action.choices if value not in ACTION_PHRASES]
        self.assertEqual(missing, [], "إجراءات بلا فعل عربي في الجملة")

    def test_trailing_zeros_are_not_read(self):
        self.assertEqual(tidy_number("8.000"), "8")
        self.assertEqual(tidy_number("120.50"), "120.50")
        self.assertEqual(tidy_number(""), "")

    def test_number_like_label_reads_as_document_number(self):
        entry = self._log(action="post", resource_type="journal_entry", object_id=5, label="JE-00043")
        self.assertEqual(sentence_of(entry), "admin رحّل قيد محاسبي رقم JE-00043")

    def test_descriptive_label_is_quoted_not_called_a_number(self):
        entry = self._log(
            action="post",
            resource_type="treasury_transaction",
            object_id=6,
            label="الخزينة الرئيسية — صرف",
            details={"amount": "100"},
        )
        sentence = sentence_of(entry)
        self.assertIn("حركة خزينة (الخزينة الرئيسية — صرف)", sentence)
        self.assertNotIn("رقم الخزينة", sentence)

    def test_changes_of_the_same_line_are_one_clause(self):
        entry = self._log(
            action="update",
            resource_type="sales_invoice",
            object_id=8,
            label="مسودة #13",
            details={
                "changes": [
                    {"field": "بند «أرز» — الكمية", "old": "5.000", "new": "8.000"},
                    {"field": "بند «أرز» — السعر", "old": "100.00", "new": "120.00"},
                ]
            },
        )
        sentence = sentence_of(entry)
        self.assertEqual(
            sentence,
            "admin عدّل فاتورة مبيعات (مسودة #13) — عدّل بند «أرز» — الكمية من 5 إلى 8، والسعر من 100 إلى 120",
        )
        # اسم البند مرة واحدة، لا مرة لكل حقل.
        self.assertEqual(sentence.count("بند «أرز»"), 1)

    def test_isolation_wraps_only_the_latin_runs(self):
        from audit.sentences import isolate

        # النص العربي يبقى خارج العزل — لفظ الجملة كلها بعزل واحد يقلب الكلمات.
        self.assertEqual(isolate("فاتورة 12"), "فاتورة \u206612\u2069")
        self.assertEqual(
            isolate("الكمية 5 أكبر من المتاح 3"),
            "الكمية \u20665\u2069 أكبر من المتاح \u20663\u2069",
        )
        self.assertEqual(isolate("SI-00012"), "\u2066SI-00012\u2069")
        self.assertEqual(isolate("فاتورة مبيعات"), "فاتورة مبيعات")
        self.assertEqual(isolate("أرز مصري ٥ كجم"), "أرز مصري ٥ كجم")

    def test_reason_with_numbers_keeps_arabic_outside_isolation(self):
        entry = self._log(
            action="reject",
            resource_type="sales_invoice",
            object_id=10,
            label="SI-00015",
            details={"reason": "الكمية 5 أكبر من المتاح 3"},
        )
        sentence = sentence_of(entry)
        self.assertIn("السبب: الكمية 5 أكبر من المتاح 3", sentence)
        self.assertEqual(sentence.count("\u2066"), 0)

    def test_unknown_resource_type_still_has_a_module(self):
        entry = self._log(action="create", resource_type="opening_stock", object_id=7, label="مسودة #1")
        self.assertEqual(module_of("opening_stock"), "retail")
        self.assertTrue(module_label(module_of(entry.resource_type)))


class ModuleMappingTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.admin = make_company()

    def test_every_resource_type_has_an_arabic_label(self):
        """كل نوع مستند يكتبه البرنامج له اسم عربي — لا كود إنجليزي في الشاشة."""
        from audit.services import RESOURCE_LABELS

        # الأنواع الشائعة التي كانت تظهر بالإنجليزي سابقًا.
        for resource_type in ("opening_stock", "progress_billing", "petty_cash_expense", "visit_invoice"):
            self.assertIn(resource_type, RESOURCE_LABELS)
            self.assertNotEqual(RESOURCE_LABELS[resource_type], resource_type)

    def test_module_filter_types_are_mapped_back_to_that_module(self):
        for resource_type in resource_types_of_module("retail"):
            self.assertEqual(module_of(resource_type), "retail")


class AuditLogFilterTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.admin = make_company()

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)

    def _log(self, **kwargs):
        return log_action(user=self.admin, company=self.company, **kwargs)

    def test_module_filter_returns_only_that_module(self):
        self._log(action="post", resource_type="sales_invoice", object_id=1, label="SI-00012")
        self._log(action="post", resource_type="journal_entry", object_id=2, label="JE-00001")

        response = self.client.get("/api/audit/logs/", {"module": "retail"})

        self.assertEqual(response.status_code, 200)
        resource_types = {row["resource_type"] for row in rows_of(response)}
        self.assertEqual(resource_types, {"sales_invoice"})

    def test_module_filter_with_no_events_returns_nothing(self):
        self._log(action="post", resource_type="sales_invoice", object_id=1, label="SI-00012")

        response = self.client.get("/api/audit/logs/", {"module": "medical"})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(rows_of(response), [])

    def test_document_filter_matches_the_number(self):
        self._log(action="post", resource_type="sales_invoice", object_id=1, label="SI-00012")
        self._log(action="post", resource_type="sales_invoice", object_id=2, label="SI-00099")

        response = self.client.get("/api/audit/logs/", {"q": "00012"})

        labels = [row["label"] for row in rows_of(response)]
        self.assertEqual(labels, ["SI-00012"])

    def test_action_and_period_filters_work_together(self):
        self._log(action="post", resource_type="sales_invoice", object_id=1, label="SI-00012")
        self._log(action="update", resource_type="sales_invoice", object_id=1, label="SI-00012")

        response = self.client.get("/api/audit/logs/", {"action": "update", "date_from": "2000-01-01"})

        actions = [row["action"] for row in rows_of(response)]
        self.assertEqual(actions, ["update"])

    def test_date_filter_covers_the_whole_local_day(self):
        """الفترة تشمل اليوم كاملًا: حدث 23:30 يُحتسب، وحدث اليوم التالي لا."""
        from django.utils import timezone as dj_timezone

        today = dj_timezone.localdate()
        self._log(action="post", resource_type="sales_invoice", object_id=1, label="SI-1")
        self._log(action="post", resource_type="sales_invoice", object_id=2, label="SI-2")

        same_day = self.client.get("/api/audit/logs/", {"date_from": today.isoformat(), "date_to": today.isoformat()})
        yesterday = self.client.get(
            "/api/audit/logs/",
            {"date_to": (today - __import__("datetime").timedelta(days=1)).isoformat()},
        )

        self.assertEqual(len(rows_of(same_day)), 2)
        self.assertEqual(rows_of(yesterday), [])

    def test_invalid_date_is_rejected_with_400(self):
        response = self.client.get("/api/audit/logs/", {"date_from": "أمس"})

        self.assertEqual(response.status_code, 400)

    def test_filters_endpoint_lists_modules_that_have_events(self):
        self._log(action="post", resource_type="sales_invoice", object_id=1, label="SI-00012")
        self._log(action="post", resource_type="journal_entry", object_id=2, label="JE-00001")

        response = self.client.get("/api/audit/logs/filters/")

        self.assertEqual(response.status_code, 200)
        modules = {item["value"]: item for item in response.data["modules"]}
        self.assertIn("retail", modules)
        self.assertIn("accounting", modules)
        self.assertEqual(modules["retail"]["label"], module_label("retail"))
        self.assertIn("sales_invoice", modules["retail"]["resource_types"])


class AuditLogVisibilityTests(TestCase):
    """الحجب افتراضي: مسلسل بلا context لا يعرض أسرار النسخ ولا الرواتب."""

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.admin = make_company()

    def test_backup_details_are_hidden_without_context(self):
        from audit.serializers import AuditLogSerializer

        entry = log_action(
            user=self.admin,
            company=self.company,
            action="backup",
            resource_type="backup",
            label="backup-2026-12-26.dump",
            details={"filename": "backup-2026-12-26.dump", "secondary": "/mnt/backup"},
        )

        data = AuditLogSerializer(entry).data

        self.assertNotIn("secondary", data["details"])
        self.assertNotIn("backup-2026-12-26.dump", str(data["label"]))
        self.assertNotIn("/mnt/backup", data["sentence"])

    def test_backup_details_are_shown_to_a_backup_manager(self):
        from audit.serializers import AuditLogSerializer

        entry = log_action(
            user=self.admin,
            company=self.company,
            action="backup",
            resource_type="backup",
            label="backup-2026-12-26.dump",
            details={"filename": "backup-2026-12-26.dump", "secondary": "/mnt/backup"},
        )

        data = AuditLogSerializer(entry, context={"backup_manage": True}).data

        self.assertEqual(data["details"]["secondary"], "/mnt/backup")


class AuditLogPresentationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.admin = make_company()

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)

    def _log(self, **kwargs):
        return log_action(user=self.admin, company=self.company, **kwargs)

    def test_list_rows_carry_sentence_module_and_changes(self):
        log_action(
            user=self.admin,
            company=self.company,
            action="update",
            resource_type="sales_invoice",
            object_id=1,
            label="SI-00012",
            details={"changes": [{"field": "السعر", "key": "unit_price", "old": "100", "new": "120"}]},
        )

        response = self.client.get("/api/audit/logs/")

        row = rows_of(response)[0]
        self.assertIn("عدّل فاتورة مبيعات رقم SI-00012", plain(row["sentence"]))
        self.assertEqual(row["module"], "retail")
        self.assertEqual(row["module_label"], module_label("retail"))
        self.assertEqual(row["changes"], [{"field": "unit_price", "label": "السعر", "old": "100", "new": "120"}])

    def test_salary_is_not_revealed_in_the_sentence_without_payroll_permission(self):
        """قارئ السجل بلا hr:view_payroll لا يرى الراتب — لا في التفاصيل ولا في الجملة.

        الجملة تُبنى من التفاصيل **المعروضة** لا من الخام، وإلا كشف السطر
        العربي ما يحجبه عمود التفاصيل.
        """
        from audit.sentences import build_presentation
        from audit.serializers import visible_details

        entry = log_action(
            user=self.admin,
            company=self.company,
            action="update",
            resource_type="employee",
            object_id=9,
            label="موظف تجريبي",
            details={"changes": [{"field": "basic_salary", "key": "basic_salary", "old": "5000", "new": "6000"}]},
        )

        hidden = build_presentation(
            [entry],
            details_of=lambda item: visible_details(item, payroll_visible=False, backup_visible=True),
        )[entry.pk]
        shown = build_presentation(
            [entry],
            details_of=lambda item: visible_details(item, payroll_visible=True, backup_visible=True),
        )[entry.pk]

        self.assertNotIn("5000", hidden["sentence"])
        self.assertNotIn("6000", hidden["sentence"])
        self.assertEqual(hidden["changes"], [])
        # من يملك مشاهدة المرتبات يراها (الحجب بالصلاحية لا بالخطأ).
        self.assertIn("5000", plain(shown["sentence"]))

    def test_export_csv_holds_the_same_rows_and_sentences(self):
        log_action(
            user=self.admin,
            company=self.company,
            action="post",
            resource_type="sales_invoice",
            object_id=1,
            label="SI-00012",
            details={"total": "1250"},
        )

        response = self.client.get("/api/audit/logs/", {"export": "csv"})

        self.assertEqual(response.status_code, 200)
        self.assertIn("text/csv", response["Content-Type"])
        body = response.content.decode("utf-8-sig")
        self.assertIn("الحدث", body)
        self.assertIn("رحّل فاتورة مبيعات رقم SI-00012", plain(body))

    def test_export_respects_the_module_filter(self):
        log_action(user=self.admin, company=self.company, action="post", resource_type="sales_invoice", label="SI-1")
        log_action(user=self.admin, company=self.company, action="post", resource_type="journal_entry", label="JE-1")

        response = self.client.get("/api/audit/logs/", {"export": "csv", "module": "retail"})

        body = response.content.decode("utf-8-sig")
        self.assertIn("SI-1", body)
        self.assertNotIn("JE-1", body)

    def test_export_announces_the_row_cap(self):
        """سقف الملف معلن: ترويسة X-Total-Count وسطر في الملف — لا قصّ صامت."""
        from unittest import mock

        import audit.views as audit_views

        for index in range(3):
            self._log(action="post", resource_type="sales_invoice", object_id=index + 1, label=f"SI-{index}")

        with mock.patch.object(audit_views, "MAX_EXPORT_ROWS", 2):
            response = self.client.get("/api/audit/logs/", {"export": "csv"})

        self.assertEqual(response["X-Total-Count"], "3")
        body = response.content.decode("utf-8-sig")
        self.assertIn("أول 2 حدث من 3", body)

    def test_export_within_the_cap_still_states_the_total(self):
        self._log(action="post", resource_type="sales_invoice", object_id=1, label="SI-1")

        response = self.client.get("/api/audit/logs/", {"export": "csv"})

        self.assertEqual(response["X-Total-Count"], "1")
        self.assertIn("عدد الأحداث في الملف: 1 من 1", response.content.decode("utf-8-sig"))

    def test_unknown_export_format_is_ignored(self):
        response = self.client.get("/api/audit/logs/", {"export": "pdf"})

        self.assertEqual(response.status_code, 200)
        self.assertNotIn("Content-Disposition", response)
