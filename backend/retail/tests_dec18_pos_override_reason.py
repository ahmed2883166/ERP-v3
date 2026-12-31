"""LM-001: تعديل السعر اليدوي والخصم في نقطة البيع بلا حد ولا سبب.

العيب على الكود:
- `pos_sale` كان يطلب صلاحية `retail:approve` لأي تعديل سعر أو خصم، ثم
  يمرّ التعديل بلا حد: حامل الصلاحية يبيع بسعر ١٠ بدل ١٠٠ أو بخصم ٩٠%
  بلا أي سقف.
- الخصم الفعلي من تعديل السعر اليدوي كان يمرّ خارج سياسة خصم الشركة
  تمامًا: `unit_price` المخفَّض لا يظهر في أي حقل خصم، و
  `sales_invoice_discount` يقرأ خصومات البنود وخصم الفاتورة فقط، فبوابة
  حد الخصم عند الترحيل ترى خصمًا صفرًا.
- لا يوجد أي سبب مكتوب للتعديل ولا أثر له في سجل التدقيق.

الإصلاح:
- سبب مكتوب إلزامي (٣ أحرف على الأقل) لأي تعديل سعر/ضريبة أو خصم بند أو
  خصم فاتورة، ويُسجَّل في تفاصيل حدث التدقيق مع فرق السعر ونسبة الخصم.
- فرق السعر اليدوي عن سعر الكتالوج يُحسب خصمًا فعليًا، ويُقاس مع بقية
  الخصومات على حدود سياسة خصم فاتورة البيع نفسها
  (`DiscountApprovalPolicy`). نقطة البيع تُرحّل فورًا فلا مستند بعد
  لتعليق طلب اعتماد عليه، فالتجاوز يُرفض برسالة توجّه لفاتورة بيع عادية
  تُعتمد ماليًا — ولا يُنشأ بيع فوق السياسة بلا اعتماد.
- المعاينة (`preview_pos_sale`) تخضع لنفس السقف، فتظهر الرسالة في الشاشة
  قبل إتمام البيع لا بعده.
"""

from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account
from approvals.models import DiscountApprovalPolicy
from approvals.services import sales_invoice_discount
from audit.models import AuditLog
from partners.services import create_customer_with_opening
from retail.models import Product, SalesInvoice, SalesInvoiceAdjustmentItem, Stock
from retail.services import pos_sale
from retail.tests import make_company
from treasury.models import TreasuryAccount

POS_SALE_URL = "/api/retail/pos-sale/"
POS_PREVIEW_URL = "/api/retail/pos-preview/"
POS_SESSIONS_URL = "/api/retail/pos-sessions/"


class PosManualPriceAndDiscountGuardTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل نقطة بيع", opening_balance=0)
        cls.cash = TreasuryAccount.objects.create(
            company=cls.company,
            name="درج الفرع",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(cls.company, "1000"),
            current_balance=Decimal("500"),
            branch=cls.branch,
        )
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف نقطة بيع",
            sku="POS-LM1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
        )
        Stock.objects.create(
            company=cls.company,
            branch=cls.branch,
            product=cls.product,
            quantity=Decimal("50"),
        )

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        resp = self.client.post(
            POS_SESSIONS_URL,
            {"branch": self.branch.pk, "treasury_account": self.cash.pk, "opening_balance": "500"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)

    # ------------------------------------------------------------ مساعدات
    def _sale(self, **kwargs):
        params = {
            "company": self.company,
            "branch": self.branch,
            "payment_method": "CASH",
            "treasury_account": self.cash,
            "items": [{"product": self.product, "quantity": Decimal("2")}],
            "created_by": self.user,
            "can_override_price": True,
        }
        params.update(kwargs)
        return pos_sale(**params)

    def _override(self, price):
        return [{"product": self.product.pk, "unit_price": price}]

    def _no_invoice(self):
        return not SalesInvoice.objects.filter(customer=self.customer).exists()

    # ------------------------------------------------------------ السبب
    def test_price_override_without_reason_is_rejected(self):
        """تعديل السعر بلا سبب مكتوب مرفوض — كان يمرّ بصلاحية الاعتماد وحدها."""
        with self.assertRaisesMessage(ValueError, "سببًا مكتوبًا"):
            self._sale(price_overrides=self._override("90"))
        self.assertTrue(self._no_invoice())

    def test_invoice_discount_without_reason_is_rejected(self):
        with self.assertRaisesMessage(ValueError, "سببًا مكتوبًا"):
            self._sale(invoice_discount=Decimal("10"))
        self.assertTrue(self._no_invoice())

    def test_line_discount_without_reason_is_rejected(self):
        with self.assertRaisesMessage(ValueError, "سببًا مكتوبًا"):
            self._sale(items=[{"product": self.product, "quantity": Decimal("2"), "discount_amount": Decimal("10")}])
        self.assertTrue(self._no_invoice())

    def test_short_reason_is_rejected(self):
        with self.assertRaisesMessage(ValueError, "سببًا مكتوبًا"):
            self._sale(price_overrides=self._override("90"), override_reason="  خ ")
        self.assertTrue(self._no_invoice())

    def test_sale_without_override_needs_no_reason(self):
        """البيع العادي بلا تعديل ولا خصم لا يطلب سببًا."""
        invoice = self._sale()
        self.assertEqual(invoice.status, SalesInvoice.Status.POSTED)

    def test_override_with_reason_is_posted_and_audited(self):
        """السبب وفرق السعر يُسجَّلان في تدقيق الإنشاء، لا يضيعان في الطلب."""
        invoice = self._sale(price_overrides=self._override("90"), override_reason="عرض خاص بموافقة المدير")

        self.assertEqual(invoice.status, SalesInvoice.Status.POSTED)
        log = AuditLog.objects.filter(
            resource_type="sales_invoice", object_id=invoice.pk, action=AuditLog.Action.CREATE
        ).first()
        self.assertIsNotNone(log)
        self.assertEqual(log.details.get("override_reason"), "عرض خاص بموافقة المدير")
        self.assertEqual(Decimal(log.details.get("manual_price_discount")), Decimal("20.00"))
        self.assertEqual(Decimal(log.details.get("discount_pct")), Decimal("10.00"))

    # -------------------------------------------------------------- الحد
    def test_price_override_beyond_policy_percent_is_rejected(self):
        """سعر ٦٠ بدل ١٠٠ = خصم فعلي ٤٠% يتجاوز حد الشركة ١٠% — رغم الصلاحية والسبب."""
        DiscountApprovalPolicy.objects.create(
            company=self.company, sales_max_discount_pct=Decimal("10"), is_active=True
        )

        with self.assertRaisesMessage(ValueError, "البيع مرفوض"):
            self._sale(price_overrides=self._override("60"), override_reason="عرض خاص")
        self.assertTrue(self._no_invoice())

    def test_manual_price_discount_counts_against_amount_cap(self):
        """حد المبلغ يحكم فرق السعر اليدوي وحده (لا خصم بند ولا خصم فاتورة)."""
        DiscountApprovalPolicy.objects.create(
            company=self.company, sales_max_discount_amount=Decimal("15"), is_active=True
        )

        with self.assertRaisesMessage(ValueError, "البيع مرفوض"):
            self._sale(price_overrides=self._override("90"), override_reason="عرض خاص")
        self.assertTrue(self._no_invoice())

    def test_override_within_policy_is_posted(self):
        """فرق ٥% داخل حد ١٠% يمرّ ويُسجَّل."""
        DiscountApprovalPolicy.objects.create(
            company=self.company, sales_max_discount_pct=Decimal("10"), is_active=True
        )

        invoice = self._sale(price_overrides=self._override("95"), override_reason="خصم عميل دائم")
        self.assertEqual(invoice.status, SalesInvoice.Status.POSTED)

    def test_invoice_discount_beyond_policy_is_rejected_even_with_reason(self):
        """خصم الفاتورة فوق حد الشركة مرفوض كذلك (نفس السقف)."""
        DiscountApprovalPolicy.objects.create(
            company=self.company, sales_max_discount_pct=Decimal("10"), is_active=True
        )

        with self.assertRaisesMessage(ValueError, "البيع مرفوض"):
            self._sale(invoice_discount=Decimal("50"), override_reason="خصم كبير")
        self.assertTrue(self._no_invoice())

    def test_preview_rejects_override_beyond_policy(self):
        """المعاينة تخضع لنفس السقف: الرسالة تظهر قبل إتمام البيع."""
        DiscountApprovalPolicy.objects.create(
            company=self.company, sales_max_discount_pct=Decimal("10"), is_active=True
        )

        resp = self.client.post(
            POS_PREVIEW_URL,
            {
                "company": self.company.pk,
                "items": [{"product": self.product.pk, "quantity": "2"}],
                "price_overrides": self._override("60"),
            },
            format="json",
        )

        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("البيع مرفوض", str(resp.data))

    def test_preview_percentage_matches_the_sale_percentage(self):
        """نسبة المعاينة = نسبة البيع لنفس السلة (قفل ضد أي انحراف مستقبلي)."""
        from approvals.services import sales_invoice_discount
        from retail.services import _pos_effective_discount, _resolve_pos_lines, preview_pos_sale

        DiscountApprovalPolicy.objects.create(
            company=self.company, sales_max_discount_pct=Decimal("40"), is_active=True
        )
        self._customer_deduction(5)
        items = [{"product": self.product, "quantity": Decimal("2")}]
        overrides = self._override("90")
        preview_pos_sale(
            company=self.company,
            items=items,
            customer=self.customer,
            price_overrides=overrides,
            can_override_price=True,
        )
        invoice = self._sale(customer=self.customer, price_overrides=overrides, override_reason="عرض خاص")

        resolved, used, _applied_list = _resolve_pos_lines(
            company=self.company,
            items=items,
            customer=self.customer,
            price_overrides=overrides,
            can_override_price=True,
            branch=self.branch,
        )
        preview_pct, _amount, _manual = _pos_effective_discount(
            resolved,
            used,
            Decimal("0"),
            extra_discount=Decimal("9.00"),  # 5% من صافي 180
        )
        sale_pct, _sale_amount = sales_invoice_discount(invoice)

        self.assertEqual(preview_pct, sale_pct)
        self.assertEqual(sale_pct, Decimal("14.50"))  # (20 فرق سعر + 9 بند خصم) / 200

    # ------------------------------------- بنود العميل المرنة والحد
    def _customer_deduction(self, percent):
        return SalesInvoiceAdjustmentItem.objects.create(
            company=self.company,
            customer=self.customer,
            name="خصم تعاقدي",
            kind=SalesInvoiceAdjustmentItem.Kind.DEDUCTION,
            calc_type=SalesInvoiceAdjustmentItem.CalcType.PERCENT,
            value=Decimal(str(percent)),
            account=get_account(self.company, "4000"),
            apply_by_default=True,
            is_active=True,
        )

    def test_customer_default_deduction_cannot_bypass_the_policy(self):
        """بند خصم افتراضي ٢٠% للعميل مع سقف شركة ١٥%: البيع يُرفض.

        الفحص كان قبل `apply_sales_invoice_adjustments`، فالسلة تعدّي
        بخصومات صفر ثم يرمي البند ٢٠% على الفاتورة بعد الفحص.
        """
        DiscountApprovalPolicy.objects.create(
            company=self.company, sales_max_discount_pct=Decimal("15"), is_active=True
        )
        self._customer_deduction(20)

        with self.assertRaisesMessage(ValueError, "البيع مرفوض"):
            self._sale(customer=self.customer)
        self.assertTrue(self._no_invoice())

    def test_customer_deduction_within_the_policy_still_posts(self):
        DiscountApprovalPolicy.objects.create(
            company=self.company, sales_max_discount_pct=Decimal("25"), is_active=True
        )
        self._customer_deduction(20)

        invoice = self._sale(customer=self.customer)

        self.assertEqual(invoice.status, SalesInvoice.Status.POSTED)
        self.assertTrue(invoice.adjustments.exists())

    def test_manual_price_discount_is_stored_on_the_invoice(self):
        """فرق السعر اليدوي يُثبَّت على المستند لا في سجل التدقيق وحده."""
        invoice = self._sale(price_overrides=self._override("90"), override_reason="عرض خاص")

        invoice.refresh_from_db()
        self.assertEqual(invoice.manual_price_discount, Decimal("20.00"))
        # خصم الفاتورة لا يتغير: السعر نفسه هو المخفَّض، فالطرح مرتين خطأ.
        self.assertEqual(invoice.discount_total, Decimal("0.00"))
        pct, amount = sales_invoice_discount(invoice)
        self.assertEqual(amount, Decimal("20.00"))
        self.assertEqual(pct, Decimal("10.00"))

    def test_stored_manual_discount_feeds_the_discount_gate(self):
        """الخصم المخزَّن يدخل حساب سياسة الخصم على المستند نفسه."""
        invoice = self._sale(price_overrides=self._override("95"), override_reason="عرض خاص")
        invoice.refresh_from_db()

        pct, amount = sales_invoice_discount(invoice)

        self.assertEqual(amount, Decimal("10.00"))
        self.assertEqual(pct, Decimal("5.00"))
        # وسقف ٣% على المستند المخزَّن يرفض: الخصم المخزَّن يُقرأ لا يُتجاهل.
        DiscountApprovalPolicy.objects.create(company=self.company, sales_max_discount_pct=Decimal("3"), is_active=True)
        from approvals.services import check_discount_policy

        blocked, _reason = check_discount_policy(self.company, "SALES_INVOICE", pct, amount)
        self.assertTrue(blocked)

    # --------------------------------------------------------------- API
    def test_api_requires_reason_for_override(self):
        body = {
            "branch": self.branch.pk,
            "customer": self.customer.pk,
            "items": [{"product": self.product.pk, "quantity": "2"}],
            "price_overrides": self._override("90"),
        }

        resp = self.client.post(POS_SALE_URL, body, format="json")

        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("سببًا مكتوبًا", str(resp.data))

        resp = self.client.post(POS_SALE_URL, {**body, "override_reason": "عرض خاص بموافقة المدير"}, format="json")

        self.assertEqual(resp.status_code, 201, resp.content)
