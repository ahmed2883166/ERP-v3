"""سجل المستند بنمط chatter: أسماء لا معرّفات، وانتقال حالة، وملاحظات.

هذه الاختبارات تحرس ما يراه المستخدم في تاب «السجل» داخل المستند:

- اسم العميل/الفرع بالعربي لا معرّفه الرقمي.
- اسم الحقل بالعربي من الموديل، لا مفتاحه الإنجليزي.
- تغيير الحالة حدث مستقل يقرأ «مسودة ← بانتظار الاعتماد».
- الترتيب الأحدث أولًا.
- الملاحظات الداخلية: تُقرأ مع المستند، وتُكتب بصلاحية تعديله فقط.
- عدد الاستعلامات لا ينمو مع عدد الأحداث (لا N+1 في حلّ الأسماء).
"""

import datetime
from decimal import Decimal

from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient

from audit.models import AuditLog, DocumentNote
from core.models import User
from partners.services import create_customer_with_opening
from retail.models import Product, Stock
from retail.tests import make_approver, make_company

from .chatter import build_changes, field_label


class DocumentChatterTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.company.sales_invoice_approval_required = True
        cls.company.save(update_fields=["sales_invoice_approval_required"])
        cls.approver = make_approver(cls.company, cls.branch)
        cls.customer = create_customer_with_opening(company=cls.company, name="شركة النيل", opening_balance=0)
        cls.other_customer = create_customer_with_opening(company=cls.company, name="شركة الصفا", opening_balance=0)
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف أ",
            sku="A1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        Stock.objects.create(company=cls.company, branch=cls.branch, product=cls.product, quantity=Decimal("10"))
        cls.today = str(datetime.date.today())

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.approver.refresh_from_db()

    def _create_invoice(self):
        body = {
            "branch": self.branch.pk,
            "customer": self.customer.pk,
            "payment_method": "CREDIT",
            "invoice_date": self.today,
            "lines": [{"product": self.product.pk, "quantity": "2", "price": "100"}],
        }
        resp = self.client.post("/api/retail/invoices/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data["id"]

    def _history(self, invoice_id):
        resp = self.client.get(f"/api/retail/invoices/{invoice_id}/history/")
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.data

    def test_history_shows_names_instead_of_raw_ids(self):
        invoice_id = self._create_invoice()
        resp = self.client.patch(
            f"/api/retail/invoices/{invoice_id}/",
            {"customer": self.other_customer.pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)

        rows = self._history(invoice_id)
        update = next(row for row in rows if row["action"] == "update")
        change = next(c for c in update["changes"] if c["field"] == "customer")

        self.assertEqual(change["label"], "العميل")
        self.assertEqual(change["old"], "شركة النيل")
        self.assertEqual(change["new"], "شركة الصفا")
        # لا معرّفات رقمية في ما يراه المستخدم.
        self.assertNotIn(str(self.customer.pk), change["old"])

    def test_status_transition_is_its_own_readable_event(self):
        invoice_id = self._create_invoice()
        self.client.post(f"/api/retail/invoices/{invoice_id}/submit/", {}, format="json")

        rows = self._history(invoice_id)
        submit = next(row for row in rows if row["action"] == "submit")

        self.assertEqual(submit["status"], {"from": "مسودة", "to": "بانتظار الاعتماد"})
        self.assertEqual(submit["user_name"], self.user.get_full_name() or self.user.username)
        self.assertEqual(submit["verb_label"], "أرسل المستند للاعتماد")

    def test_approval_records_who_approved(self):
        invoice_id = self._create_invoice()
        self.client.post(f"/api/retail/invoices/{invoice_id}/submit/", {}, format="json")
        self.client.force_authenticate(user=self.approver)
        resp = self.client.post(f"/api/retail/invoices/{invoice_id}/approve/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)

        rows = self._history(invoice_id)
        approve = next(row for row in rows if row["action"] == "approve")
        self.assertEqual(approve["status"], {"from": "بانتظار الاعتماد", "to": "معتمدة"})
        self.assertEqual(approve["user_name"], self.approver.get_full_name() or self.approver.username)

    def test_newest_event_comes_first(self):
        invoice_id = self._create_invoice()
        self.client.post(f"/api/retail/invoices/{invoice_id}/submit/", {}, format="json")

        rows = self._history(invoice_id)

        self.assertEqual(rows[0]["action"], "submit")
        self.assertEqual(rows[-1]["action"], "create")

    def test_query_count_does_not_grow_with_events(self):
        """الأسماء تُحلّ لكل حقل مرة واحدة، لا مرة لكل حدث."""
        invoice_id = self._create_invoice()
        self.client.patch(
            f"/api/retail/invoices/{invoice_id}/",
            {"customer": self.other_customer.pk},
            format="json",
        )
        with CaptureQueriesContext(connection) as few:
            short_history = self._history(invoice_id)
        for _ in range(5):
            self.client.patch(
                f"/api/retail/invoices/{invoice_id}/",
                {"customer": self.customer.pk},
                format="json",
            )
            self.client.patch(
                f"/api/retail/invoices/{invoice_id}/",
                {"customer": self.other_customer.pk},
                format="json",
            )
        with CaptureQueriesContext(connection) as many:
            long_history = self._history(invoice_id)

        self.assertGreaterEqual(len(long_history), len(short_history) + 10)
        self.assertEqual(len(many), len(few))


class DocumentNoteTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.customer = create_customer_with_opening(company=self.company, name="شركة النيل", opening_balance=0)
        self.product = Product.objects.create(
            company=self.company,
            name="صنف أ",
            sku="A1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        Stock.objects.create(company=self.company, branch=self.branch, product=self.product, quantity=Decimal("10"))
        body = {
            "branch": self.branch.pk,
            "customer": self.customer.pk,
            # آجلة: الفاتورة النقدية بقت تطلب حساب خزينة صريحًا (تغيير #719)،
            # والاختبار هنا عن ملاحظات المستند لا عن مسار النقد.
            "payment_method": "CREDIT",
            "invoice_date": str(datetime.date.today()),
            "lines": [{"product": self.product.pk, "quantity": "1", "price": "100"}],
        }
        resp = self.client.post("/api/retail/invoices/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.invoice_id = resp.data["id"]

    def test_note_is_written_read_and_kept_out_of_the_audit_trail(self):
        resp = self.client.post(
            f"/api/retail/invoices/{self.invoice_id}/notes/",
            {"body": "اتفقت مع العميل على التحصيل الأسبوع القادم."},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["body"], "اتفقت مع العميل على التحصيل الأسبوع القادم.")

        listed = self.client.get(f"/api/retail/invoices/{self.invoice_id}/notes/")
        self.assertEqual(listed.status_code, 200, listed.content)
        self.assertEqual(len(listed.data), 1)
        self.assertEqual(listed.data[0]["user_name"], self.user.get_full_name() or self.user.username)

        # الملاحظة ليست حدث تدقيق: السجل يبقى أحداث المستند وحدها.
        actions = [row["action"] for row in self.client.get(f"/api/retail/invoices/{self.invoice_id}/history/").data]
        self.assertEqual(actions, ["create"])
        self.assertEqual(DocumentNote.objects.count(), 1)

    def test_empty_note_is_refused(self):
        resp = self.client.post(f"/api/retail/invoices/{self.invoice_id}/notes/", {"body": "   "}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_note_requires_edit_permission(self):
        # مستخدم يرى الفواتير ولا يعدّلها.
        viewer = User.objects.create_user(
            username="viewer1",
            password="<redacted>",
            company=self.company,
            branch=self.branch,
        )
        from permissions.services import assign_role, seed_default_roles

        roles = seed_default_roles(self.company)
        assign_role(viewer, roles["viewer"], self.company, self.branch)
        self.client.force_authenticate(user=viewer)

        resp = self.client.post(f"/api/retail/invoices/{self.invoice_id}/notes/", {"body": "ملاحظة"}, format="json")
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertEqual(DocumentNote.objects.count(), 0)


class ChatterFieldLabelTests(TestCase):
    """اسم الحقل يُقرأ من الموديل، فلا يظهر مفتاح إنجليزي في السجل."""

    def test_model_verbose_name_is_used(self):
        from retail.models import SalesInvoice as Model

        label = field_label(Model, "customer")
        self.assertTrue(label)
        self.assertNotEqual(label, "customer")

    def test_unknown_field_passes_through(self):
        self.assertEqual(field_label(None, "العميل"), "العميل")

    def test_changes_are_built_per_entry(self):
        entry = AuditLog(
            action="update",
            resource_type="sales_invoice",
            details={"changes": [{"field": "notes", "old": "", "new": "ملاحظة"}]},
        )
        rows = build_changes("sales_invoice", [entry])
        # المسمّى من الموديل نفسه، لا مفتاح إنجليزي.
        self.assertIn("ملاحظ", rows[0][0]["label"])
        self.assertEqual(rows[0][0]["new"], "ملاحظة")

    def test_event_written_label_is_kept_with_model_key(self):
        """حدث كتب مسمّاه العربي ومفتاحه: يُعرض المسمّى وتُحلّ القيمة بالمفتاح."""
        entry = AuditLog(
            action="update",
            resource_type="sales_invoice",
            details={"changes": [{"field": "العميل", "key": "customer", "old": 1, "new": 2}]},
        )
        rows = build_changes("sales_invoice", [entry])
        self.assertEqual(rows[0][0]["label"], "العميل")
