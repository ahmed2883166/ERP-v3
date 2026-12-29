"""LM-001 في الفواتير العادية: فرق السعر اليدوي عن قائمة الأسعار.

العيب على الكود:
- `SalesInvoiceSerializer` كان يأخذ `unit_price` المُدخل كما هو
  (retail/serializers.py:1585-1592 ومسار التعديل :1800-1830)، ويجمع في
  `price_list_discount_fc` نصيب قائمة الأسعار من خصم السطر فقط — لا شيء
  يسجّل الفرق بين سعر القائمة والسعر المكتوب.
- `manual_price_discount` كان يُكتب في نقطة البيع وحدها
  (retail/services.py:4501-4509). ففاتورة بيع عادية بسعر ٦٠ بدل ١٠٠ كانت
  تمرّ: `invoice_discount_components` (approvals/services.py:188-190) يقرأ
  الحقل صفرًا، فبوابة حد الخصم عند الترحيل ترى خصمًا صفرًا، وتقارير الخصم
  لا ترى الفرق، ولا سبب مكتوب ولا أثر في التدقيق.

الإصلاح:
- الفرق (سعر القائمة − السعر المكتوب) × الكمية يُجمع في
  `manual_price_discount` في مساري الإنشاء والتعديل.
- سبب مكتوب إلزامي عند أي فرق (`validate_override_reason` — نفس قاعدة نقطة
  البيع)، يُسجَّل في تفاصيل حدث التدقيق.
- `sales_invoice_discount` يقرأ الحقل أصلًا، فالنسبة والمبلغ يدخلان فحص حد
  الاعتماد بلا تغيير في approvals.
- الإيراد لا يتغيّر: الإجمالي يظل مبنيًا على السعر المكتوب نفسه؛ الحقل
  تصنيف للخصم لا خصمًا إضافيًا.
- الوحدة البديلة مستثناة: سعرها ليس سعر قائمة الأساس فلا يُقارن به.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from approvals.services import invoice_discount_components, sales_invoice_discount
from audit.models import AuditLog
from partners.services import create_customer_with_opening
from retail.models import Product, SalesInvoice
from retail.tests import make_company

INVOICES_URL = "/api/retail/invoices/"


class ManualPriceDiscountOnInvoiceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل فرق السعر", opening_balance=0)
        # سعر قائمة الصنف ١٠٠ — كل فرق يُقاس عليه.
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف بسعر قائمة",
            sku="MPD-1",
            purchase_price=Decimal("40"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _payload(self, price, quantity="2", **extra):
        payload = {
            "branch": self.branch.pk,
            "customer": self.customer.pk,
            "invoice_date": str(datetime.date.today()),
            # آجلة: الاختبار عن فرق السعر لا عن مسار النقد.
            "payment_method": "CREDIT",
            "lines": [{"product": self.product.pk, "quantity": quantity, "price": price}],
        }
        payload.update(extra)
        return payload

    # ------------------------------------------------- فرق بسيط + الإيراد
    def test_small_gap_is_recorded_and_revenue_is_unchanged(self):
        """سعر ٩٠ بدل ١٠٠ × ٢: الفرق ٢٠ يُسجَّل، والإجمالي ١٨٠ لا ١٦٠."""
        resp = self.client.post(
            INVOICES_URL,
            self._payload("90", manual_price_discount_reason="عميل دائم"),
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice = SalesInvoice.objects.get(pk=resp.data["id"])
        self.assertEqual(invoice.manual_price_discount, Decimal("20.00"))
        # الإيراد من السعر المكتوب نفسه: الفرق تصنيف خصم لا خصم إضافي.
        self.assertEqual(invoice.total, Decimal("180.00"))
        gross_fc, discount_fc = invoice_discount_components(invoice)
        self.assertEqual(gross_fc, Decimal("200.00"))
        self.assertEqual(discount_fc, Decimal("20.00"))
        # النسبة والمبلغ اللذان يقرأهما فحص حد الاعتماد.
        pct, amount = sales_invoice_discount(invoice)
        self.assertEqual(amount, Decimal("20.00"))
        self.assertEqual(pct, Decimal("10.00"))

    def test_gap_without_reason_is_rejected(self):
        resp = self.client.post(INVOICES_URL, self._payload("90"), format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("manual_price_discount_reason", resp.data)
        self.assertFalse(SalesInvoice.objects.filter(customer=self.customer).exists())

    def test_filler_reason_is_rejected(self):
        resp = self.client.post(
            INVOICES_URL,
            self._payload("90", manual_price_discount_reason="خصم"),
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("manual_price_discount_reason", resp.data)

    def test_gap_is_written_to_the_audit_log(self):
        resp = self.client.post(
            INVOICES_URL,
            self._payload("90", manual_price_discount_reason="بضاعة بها عيب بسيط"),
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        log = AuditLog.objects.filter(
            resource_type="sales_invoice", object_id=resp.data["id"], action=AuditLog.Action.CREATE
        ).first()
        self.assertIsNotNone(log)
        self.assertEqual(Decimal(log.details.get("manual_price_discount")), Decimal("20.00"))
        self.assertEqual(log.details.get("manual_price_discount_reason"), "بضاعة بها عيب بسيط")

    # ------------------------------------------- فرق كبير يعدّي الحد
    def test_large_gap_crosses_the_discount_cap(self):
        """سعر ٦٠ بدل ١٠٠ × ٢ = خصم فعلي ٤٠٪ على ٢٠٠ — يدخل فحص الحد."""
        resp = self.client.post(
            INVOICES_URL,
            self._payload("60", manual_price_discount_reason="تصفية مخزون قديم"),
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice = SalesInvoice.objects.get(pk=resp.data["id"])
        self.assertEqual(invoice.manual_price_discount, Decimal("80.00"))
        self.assertEqual(invoice.total, Decimal("120.00"))
        pct, amount = sales_invoice_discount(invoice)
        # ٨٠ من ٢٠٠ = ٤٠٪: يتجاوز الحد الافتراضي ١٠٪ فتُطلب صلاحية/اعتماد.
        self.assertEqual(amount, Decimal("80.00"))
        self.assertEqual(pct, Decimal("40.00"))

    # ----------------------------------------------- بلا فرق: بلا سبب
    def test_price_at_list_needs_no_reason(self):
        resp = self.client.post(INVOICES_URL, self._payload("100"), format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice = SalesInvoice.objects.get(pk=resp.data["id"])
        self.assertEqual(invoice.manual_price_discount, Decimal("0.00"))

    # ------------------------------------------------- مسار التعديل
    def test_update_path_rebuilds_the_gap(self):
        resp = self.client.post(INVOICES_URL, self._payload("100"), format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice_id = resp.data["id"]
        resp = self.client.put(
            f"{INVOICES_URL}{invoice_id}/",
            self._payload("95", manual_price_discount_reason="تخفيض بسيط لعميل"),
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        invoice = SalesInvoice.objects.get(pk=invoice_id)
        self.assertEqual(invoice.manual_price_discount, Decimal("10.00"))
        self.assertEqual(invoice.total, Decimal("190.00"))

    def test_update_path_requires_reason_for_gap(self):
        resp = self.client.post(INVOICES_URL, self._payload("100"), format="json")
        invoice_id = resp.data["id"]
        resp = self.client.put(f"{INVOICES_URL}{invoice_id}/", self._payload("95"), format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("manual_price_discount_reason", resp.data)
