"""IS-01: سعر نقطة البيع وضريبتها من كتالوج الأصناف لا من المتصفح.

الحارس في الخدمة نفسها (retail/services.py) لا في الشاشة: أي unit_price
أو tax_rate داخل بند الطلب يُرفض 400، وتعديل السعر مسار صريح منفصل
(price_overrides) محمي بـretail:approve ويُسجَّل في التدقيق.

وهنا أيضًا FE-04: إجماليات السلة تأتي من /retail/pos-preview/ بنفس
معادلة الترحيل، وFE-06: الخصم السالب أو الأكبر من قيمة البند مرفوض.
"""

from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from audit.models import AuditLog
from accounting.services import get_account
from core.models import User
from permissions.services import assign_role, seed_default_roles
from retail.models import PosSession, Product, SalesInvoice, Stock
from retail.tests import make_company
from treasury.models import TreasuryAccount


class PosServerPriceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.admin = make_company()
        roles = seed_default_roles(cls.company)
        cls.sales = User.objects.create_user(
            username="sales-pos", password="x", role=User.Role.SALES, company=cls.company, branch=cls.branch
        )
        assign_role(cls.sales, roles["sales"], cls.company, cls.branch)
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف",
            sku="POS-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("14"),
        )
        cls.cash = TreasuryAccount.objects.create(
            company=cls.company,
            branch=cls.branch,
            name="صندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(cls.company, "1000"),
        )
        PosSession.objects.create(company=cls.company, branch=cls.branch, treasury_account=cls.cash)
        Stock.objects.create(company=cls.company, branch=cls.branch, product=cls.product, quantity=Decimal("20"))

    def setUp(self):
        self.client = APIClient()
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.sales.refresh_from_db()

    def _payload(self, **item_extra):
        item = {"product": self.product.pk, "quantity": "1"}
        item.update(item_extra)
        return {
            "branch": self.branch.pk,
            "payment_method": "CASH",
            "treasury_account": self.cash.pk,
            "items": [item],
        }

    def _post(self, user, body):
        self.client.force_authenticate(user=user)
        return self.client.post("/api/retail/pos-sale/", body, format="json")

    def _preview(self, user, body):
        self.client.force_authenticate(user=user)
        return self.client.post("/api/retail/pos-preview/", body, format="json")

    def test_unit_price_from_the_client_is_refused(self):
        resp = self._post(self.sales, self._payload(unit_price="1"))
        self.assertEqual(resp.status_code, 400, resp.content)
        # التحقق صار في مسلسل البند: السعر داخل البند حقل مجهول مرفوض
        # (أو رسالة الخدمة «السعر من الكتالوج» في المسارات التي تصلها).
        self.assertTrue(
            "unit_price" in str(resp.data) or "كتالوج" in str(resp.data) or "items" in str(resp.data),
            resp.data,
        )
        self.assertEqual(SalesInvoice.objects.count(), 0)

    def test_tax_rate_from_the_client_is_refused(self):
        resp = self._post(self.sales, self._payload(tax_rate="0"))
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(SalesInvoice.objects.count(), 0)

    def test_approve_holder_cannot_send_a_price_inside_the_item_either(self):
        """حتى حامل retail:approve يمرّ تعديله من price_overrides لا من بند السلة."""
        resp = self._post(self.admin, self._payload(unit_price="90"))
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(SalesInvoice.objects.count(), 0)

    def test_sale_uses_the_catalog_price_and_tax(self):
        resp = self._post(self.sales, self._payload())
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice = SalesInvoice.objects.get()
        line = invoice.lines.get()
        self.assertEqual(line.unit_price, Decimal("100.00"))
        self.assertEqual(line.tax_rate, Decimal("14.00"))
        self.assertEqual(invoice.total, Decimal("114.00"))

    def test_price_override_needs_the_approve_permission(self):
        body = self._payload()
        body["price_overrides"] = [{"product": self.product.pk, "unit_price": "90"}]
        resp = self._post(self.sales, body)
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("الاعتماد", resp.data["detail"])
        self.assertEqual(SalesInvoice.objects.count(), 0)

    def test_override_with_approve_permission_posts_and_is_audited(self):
        body = self._payload()
        body["price_overrides"] = [{"product": self.product.pk, "unit_price": "90"}]
        # سبب مكتوب إلزامي لأي تعديل سعر (LM-001).
        body["override_reason"] = "عرض خاص بموافقة المدير"
        resp = self._post(self.admin, body)
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice = SalesInvoice.objects.get()
        self.assertEqual(invoice.lines.get().unit_price, Decimal("90.00"))
        self.assertEqual(invoice.total, Decimal("102.60"))
        row = (
            AuditLog.objects.filter(resource_type="sales_invoice", object_id=invoice.pk, action="create")
            .order_by("-id")
            .first()
        )
        self.assertIsNotNone(row)
        overrides = row.details.get("price_overrides") or []
        self.assertEqual(len(overrides), 1)
        self.assertEqual(overrides[0]["product"], self.product.pk)
        self.assertEqual(Decimal(overrides[0]["unit_price"]), Decimal("90.00"))

    def test_override_for_a_product_outside_the_cart_is_refused(self):
        other = Product.objects.create(company=self.company, name="آخر", sku="POS-2", sale_price=Decimal("10"))
        body = self._payload()
        body["price_overrides"] = [{"product": other.pk, "unit_price": "5"}]
        resp = self._post(self.admin, body)
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_negative_line_discount_is_refused(self):
        body = self._payload(discount_amount="-5")
        resp = self._post(self.admin, body)
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_line_discount_above_the_line_value_is_refused(self):
        body = self._payload(discount_amount="150")
        resp = self._post(self.admin, body)
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_preview_refuses_a_client_price(self):
        resp = self._preview(self.sales, self._payload(unit_price="1"))
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_preview_refuses_a_negative_invoice_discount(self):
        body = self._payload()
        body["invoice_discount"] = "-1"
        resp = self._preview(self.sales, body)
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_preview_totals_equal_the_posted_invoice(self):
        second = Product.objects.create(
            company=self.company, name="صنف٢", sku="POS-3", sale_price=Decimal("100"), tax_rate=Decimal("0")
        )
        Stock.objects.create(company=self.company, branch=self.branch, product=second, quantity=Decimal("5"))
        body = {
            "branch": self.branch.pk,
            "payment_method": "CASH",
            "treasury_account": self.cash.pk,
            "items": [
                {"product": self.product.pk, "quantity": "1"},
                {"product": second.pk, "quantity": "1"},
            ],
            "invoice_discount": "20",
        }
        preview = self._preview(self.admin, body)
        self.assertEqual(preview.status_code, 200, preview.content)
        posted = self._post(self.admin, {**body, "override_reason": "خصم عميل دائم"})
        self.assertEqual(posted.status_code, 201, posted.content)
        invoice = SalesInvoice.objects.get()
        self.assertEqual(Decimal(preview.data["subtotal"]), invoice.subtotal)
        self.assertEqual(Decimal(preview.data["discount_total"]), invoice.discount_total)
        self.assertEqual(Decimal(preview.data["tax_total"]), invoice.tax_total)
        self.assertEqual(Decimal(preview.data["total"]), invoice.total)

    def test_preview_shows_the_catalog_price_for_a_cashier(self):
        resp = self._preview(self.sales, self._payload())
        self.assertEqual(resp.status_code, 200, resp.content)
        line = resp.data["lines"][0]
        self.assertEqual(Decimal(line["unit_price"]), Decimal("100"))
        self.assertEqual(Decimal(line["tax_rate"]), Decimal("14"))
        self.assertEqual(Decimal(resp.data["total"]), Decimal("114.00"))
