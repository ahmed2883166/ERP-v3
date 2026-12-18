"""سجل تدقيق المخزون: مسودات تحويل المخزون ودورة الجرد والتسويات.

يغطي:
- تحويل المخزون: إنشاء المسودة وتعديل بنودها وحذفها، مع بقاء سجلي
  الشحن والاستلام كما هما (حدث واحد لكل منهما).
- جلسة الجرد: الإنشاء، بدء العدّ (لقطة الكميات الدفترية)، إرسال العدّ
  للمراجعة، والاعتماد بسببه — والكميات قبل/بعد محفوظة في الحدث.
- التسوية: إنشاء وتعديل وحذف، وترحيلها (الفرق وقيمته والقيد).
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from audit.models import AuditLog
from core.models import Branch
from retail.models import Product, Stock, StockAdjustment, StockCountSession, StockTransfer
from retail.tests import make_approver, make_company


class InventoryAuditTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.branch_b = Branch.objects.create(company=cls.company, name="فرع ب", is_main=False)
        cls.approver = make_approver(cls.company, cls.branch)
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف مخزون",
            sku="AUD-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
            cost_method="FIFO",
        )
        cls.today = str(datetime.date.today())

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.approver_client = APIClient()
        self.approver_client.force_authenticate(user=self.approver)
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.approver.refresh_from_db()
        self.product.refresh_from_db()

    # ------------------------------------------------------------------
    # تحويل المخزون: المسودة
    # ------------------------------------------------------------------

    def _create_transfer(self, quantity="5"):
        resp = self.client.post(
            "/api/retail/transfers/",
            {
                "from_branch": self.branch.pk,
                "to_branch": self.branch_b.pk,
                "transfer_date": self.today,
                "lines": [{"product": self.product.pk, "quantity": quantity}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data

    def test_transfer_draft_create_logged_with_lines(self):
        transfer = self._create_transfer("5")
        log = AuditLog.objects.get(resource_type="stock_transfer", action="create", object_id=transfer["id"])
        self.assertEqual(log.user, self.user)
        self.assertEqual(log.company, self.company)
        self.assertEqual(log.label, transfer["number"])
        self.assertEqual(log.details["snapshot"]["from_branch"], self.branch.pk)
        self.assertEqual(log.details["snapshot"]["to_branch"], self.branch_b.pk)
        self.assertEqual(len(log.details["lines"]), 1)
        self.assertEqual(log.details["lines"][0]["product"], self.product.pk)
        self.assertEqual(Decimal(log.details["lines"][0]["quantity"]), Decimal("5"))

    def test_transfer_draft_update_logs_old_and_new_quantity(self):
        transfer = self._create_transfer("5")
        resp = self.client.patch(
            f"/api/retail/transfers/{transfer['id']}/",
            {"lines": [{"product": self.product.pk, "quantity": "7"}]},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        log = AuditLog.objects.get(resource_type="stock_transfer", action="update", object_id=transfer["id"])
        self.assertEqual(log.user, self.user)
        changes = {change["field"]: change for change in log.details["changes"]}
        field = f"بند «{self.product.name}» — الكمية"
        self.assertIn(field, changes)
        self.assertEqual(Decimal(changes[field]["old"]), Decimal("5"))
        self.assertEqual(Decimal(changes[field]["new"]), Decimal("7"))

    def test_transfer_draft_delete_logged_with_snapshot(self):
        transfer = self._create_transfer("3")
        resp = self.client.delete(f"/api/retail/transfers/{transfer['id']}/")
        self.assertEqual(resp.status_code, 204, resp.content)
        log = AuditLog.objects.get(resource_type="stock_transfer", action="delete", object_id=transfer["id"])
        self.assertEqual(log.label, transfer["number"])
        self.assertEqual(log.details["snapshot"]["lines"][0]["product"], self.product.pk)
        self.assertFalse(StockTransfer.objects.filter(pk=transfer["id"]).exists())

    def test_ship_and_receive_events_unchanged(self):
        Stock.objects.create(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("10"),
        )
        transfer = self._create_transfer("4")
        resp = self.client.post(f"/api/retail/transfers/{transfer['id']}/ship/")
        self.assertEqual(resp.status_code, 200, resp.content)
        logs = AuditLog.objects.filter(resource_type="stock_transfer", object_id=transfer["id"])
        self.assertEqual(logs.filter(action="ship").count(), 1)
        # الشحن لم يضف حدث تعديل أو ترحيل: سجلا الشحن والاستلام كما هما.
        self.assertFalse(logs.filter(action__in=("update", "post")).exists())

    def test_posted_adjustment_delete_rejected(self):
        Stock.objects.create(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("10"),
        )
        resp = self.client.post(
            "/api/retail/adjustments/",
            {
                "reason_kind": "CORRECTION",
                "branch": self.branch.pk,
                "kind": "ADJUSTMENT",
                "adjustment_date": self.today,
                "lines": [{"product": self.product.pk, "counted_quantity": "8"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        adjustment_id = resp.data["id"]
        resp = self.approver_client.post(f"/api/retail/adjustments/{adjustment_id}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        # المرحّلة لا تُحذف: القيد وحركات المخزون تبقى معلقة بلا مستند.
        resp = self.client.delete(f"/api/retail/adjustments/{adjustment_id}/")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("مرحّلة", resp.data["detail"])
        self.assertTrue(StockAdjustment.objects.filter(pk=adjustment_id).exists())
        self.assertFalse(
            AuditLog.objects.filter(resource_type="stock_adjustment", action="delete", object_id=adjustment_id).exists()
        )

    def test_single_step_transfer_post_logged(self):
        Stock.objects.create(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("10"),
        )
        transfer = self._create_transfer("4")
        resp = self.client.post(f"/api/retail/transfers/{transfer['id']}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        log = AuditLog.objects.get(resource_type="stock_transfer", action="post", object_id=transfer["id"])
        self.assertEqual(log.user, self.user)
        self.assertEqual(log.details["to_branch"], self.branch_b.name)
        self.assertEqual(log.details["status"], StockTransfer.Status.POSTED)
        self.assertEqual(AuditLog.objects.filter(resource_type="stock_transfer", object_id=transfer["id"]).count(), 2)

    # ------------------------------------------------------------------
    # جلسة الجرد
    # ------------------------------------------------------------------

    def _count_session_with_stock(self, book="10", counted="9", reason=""):
        Stock.objects.create(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal(book),
        )
        resp = self.client.post(
            "/api/retail/stock-counts/",
            {
                "branch": self.branch.pk,
                "count_date": self.today,
                "lines": [{"product": self.product.pk}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        session_id = resp.data["id"]
        resp = self.client.post(f"/api/retail/stock-counts/{session_id}/start/")
        self.assertEqual(resp.status_code, 200, resp.content)
        line_id = resp.data["lines"][0]["id"]
        resp = self.client.post(
            f"/api/retail/stock-counts/{session_id}/submit-count/",
            {"counts": [{"line_id": line_id, "counted_quantity": counted}]},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        resp = self.approver_client.post(
            f"/api/retail/stock-counts/{session_id}/approve/",
            {"reason": reason},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        return session_id

    def test_count_session_create_start_submit_logged(self):
        Stock.objects.create(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("10"),
        )
        resp = self.client.post(
            "/api/retail/stock-counts/",
            {
                "branch": self.branch.pk,
                "count_date": self.today,
                "lines": [{"product": self.product.pk}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        session_id = resp.data["id"]
        create_log = AuditLog.objects.get(resource_type="stock_count_session", action="create", object_id=session_id)
        self.assertEqual(create_log.user, self.user)
        self.assertEqual(create_log.details["lines"][0]["product"], self.product.pk)

        resp = self.client.post(f"/api/retail/stock-counts/{session_id}/start/")
        self.assertEqual(resp.status_code, 200, resp.content)
        start_log = AuditLog.objects.get(resource_type="stock_count_session", action="start", object_id=session_id)
        self.assertEqual(start_log.user, self.user)
        self.assertEqual(start_log.details["snapshot"]["status"], StockCountSession.Status.COUNTING)
        self.assertEqual(Decimal(start_log.details["lines"][0]["book_quantity"]), Decimal("10"))

        line_id = resp.data["lines"][0]["id"]
        resp = self.client.post(
            f"/api/retail/stock-counts/{session_id}/submit-count/",
            {"counts": [{"line_id": line_id, "counted_quantity": "9"}]},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        submit_log = AuditLog.objects.get(resource_type="stock_count_session", action="submit", object_id=session_id)
        self.assertEqual(submit_log.user, self.user)
        self.assertEqual(Decimal(submit_log.details["lines"][0]["book_quantity"]), Decimal("10"))
        self.assertEqual(Decimal(submit_log.details["lines"][0]["counted_quantity"]), Decimal("9"))
        self.assertEqual(Decimal(submit_log.details["lines"][0]["difference"]), Decimal("-1"))

    def test_count_approval_logs_reason_and_before_after_quantities(self):
        session_id = self._count_session_with_stock(book="10", counted="9", reason="تلف أثناء التخزين")
        session = StockCountSession.objects.get(pk=session_id)
        approve_log = AuditLog.objects.get(resource_type="stock_count_session", action="approve", object_id=session_id)
        self.assertEqual(approve_log.user, self.approver)
        self.assertEqual(approve_log.details["reason"], "تلف أثناء التخزين")
        self.assertEqual(approve_log.details["adjustment"], session.adjustment.number)
        line = approve_log.details["lines"][0]
        self.assertEqual(Decimal(line["book_quantity"]), Decimal("10"))
        self.assertEqual(Decimal(line["counted_quantity"]), Decimal("9"))
        self.assertEqual(Decimal(line["difference"]), Decimal("-1"))
        # السبب محفوظ على التسوية الناتجة نفسها، لا في السجل وحده.
        self.assertIn("تلف أثناء التخزين", session.adjustment.notes)

        # وترحيل التسوية له حدثه: الكميات قبل/بعد وقيمة الفرق.
        post_log = AuditLog.objects.get(
            resource_type="stock_adjustment", action="post", object_id=session.adjustment_id
        )
        self.assertEqual(post_log.user, self.approver)
        self.assertEqual(post_log.details["count_session"], session.number)
        post_line = post_log.details["lines"][0]
        self.assertEqual(Decimal(post_line["book_quantity"]), Decimal("10"))
        self.assertEqual(Decimal(post_line["counted_quantity"]), Decimal("9"))
        self.assertEqual(Decimal(post_line["difference"]), Decimal("-1"))
        self.assertEqual(Decimal(post_log.details["loss_value"]), Decimal("50"))
        self.assertEqual(Decimal(post_log.details["gain_value"]), Decimal("0"))

    def test_count_add_line_logged(self):
        resp = self.client.post(
            "/api/retail/stock-counts/",
            {"branch": self.branch.pk, "count_date": self.today},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        session_id = resp.data["id"]
        resp = self.client.post(
            f"/api/retail/stock-counts/{session_id}/lines/",
            {"product": self.product.pk, "counted_quantity": "3"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        log = AuditLog.objects.get(resource_type="stock_count_session", action="update", object_id=session_id)
        self.assertEqual(log.user, self.user)
        change = log.details["changes"][0]
        self.assertEqual(change["field"], f"بند «{self.product.name}» — الكمية المعدودة")
        self.assertEqual(change["old"], "")
        self.assertEqual(Decimal(change["new"]), Decimal("3"))

    def test_count_cancel_logged_with_counted_state(self):
        Stock.objects.create(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("10"),
        )
        resp = self.client.post(
            "/api/retail/stock-counts/",
            {
                "branch": self.branch.pk,
                "count_date": self.today,
                "lines": [{"product": self.product.pk}],
            },
            format="json",
        )
        session_id = resp.data["id"]
        resp = self.client.post(f"/api/retail/stock-counts/{session_id}/start/")
        line_id = resp.data["lines"][0]["id"]
        self.client.post(
            f"/api/retail/stock-counts/{session_id}/submit-count/",
            {"counts": [{"line_id": line_id, "counted_quantity": "7"}]},
            format="json",
        )
        resp = self.client.post(f"/api/retail/stock-counts/{session_id}/cancel/")
        self.assertEqual(resp.status_code, 200, resp.content)
        log = AuditLog.objects.get(resource_type="stock_count_session", action="cancel", object_id=session_id)
        self.assertEqual(log.user, self.user)
        self.assertEqual(log.details["from_status"], StockCountSession.Status.REVIEW)
        self.assertEqual(Decimal(log.details["lines"][0]["counted_quantity"]), Decimal("7"))

    # ------------------------------------------------------------------
    # التسوية اليدوية
    # ------------------------------------------------------------------

    def test_manual_adjustment_create_update_delete_logged(self):
        Stock.objects.create(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("10"),
        )
        resp = self.client.post(
            "/api/retail/adjustments/",
            {
                "reason_kind": "CORRECTION",
                "branch": self.branch.pk,
                "kind": "ADJUSTMENT",
                "adjustment_date": self.today,
                "notes": "جرد افتتاحي",
                "lines": [{"product": self.product.pk, "counted_quantity": "8"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        adjustment_id = resp.data["id"]
        create_log = AuditLog.objects.get(resource_type="stock_adjustment", action="create", object_id=adjustment_id)
        self.assertEqual(create_log.details["snapshot"]["kind"], StockAdjustment.Kind.ADJUSTMENT)
        self.assertEqual(Decimal(create_log.details["lines"][0]["system_quantity"]), Decimal("10"))
        self.assertEqual(Decimal(create_log.details["lines"][0]["counted_quantity"]), Decimal("8"))

        resp = self.client.patch(
            f"/api/retail/adjustments/{adjustment_id}/",
            {"notes": "جرد افتتاحي — تعديل"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        update_log = AuditLog.objects.get(resource_type="stock_adjustment", action="update", object_id=adjustment_id)
        self.assertEqual(update_log.details["changes"][0]["field"], "الملاحظات")
        self.assertEqual(update_log.details["changes"][0]["new"], "جرد افتتاحي — تعديل")

        resp = self.client.delete(f"/api/retail/adjustments/{adjustment_id}/")
        self.assertEqual(resp.status_code, 204, resp.content)
        delete_log = AuditLog.objects.get(resource_type="stock_adjustment", action="delete", object_id=adjustment_id)
        self.assertEqual(delete_log.details["snapshot"]["notes"], "جرد افتتاحي — تعديل")

    def test_manual_adjustment_post_logs_difference(self):
        Stock.objects.create(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("10"),
        )
        resp = self.client.post(
            "/api/retail/adjustments/",
            {
                "reason_kind": "CORRECTION",
                "branch": self.branch.pk,
                "kind": "ADJUSTMENT",
                "adjustment_date": self.today,
                "notes": "زيادة بعد إعادة العدّ",
                "lines": [{"product": self.product.pk, "counted_quantity": "12"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        adjustment_id = resp.data["id"]
        resp = self.approver_client.post(f"/api/retail/adjustments/{adjustment_id}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        log = AuditLog.objects.get(resource_type="stock_adjustment", action="post", object_id=adjustment_id)
        self.assertEqual(log.user, self.approver)
        self.assertEqual(log.details["reason"], "زيادة بعد إعادة العدّ")
        line = log.details["lines"][0]
        self.assertEqual(Decimal(line["book_quantity"]), Decimal("10"))
        self.assertEqual(Decimal(line["counted_quantity"]), Decimal("12"))
        self.assertEqual(Decimal(line["difference"]), Decimal("2"))
        self.assertEqual(Decimal(log.details["gain_value"]), Decimal("100"))
