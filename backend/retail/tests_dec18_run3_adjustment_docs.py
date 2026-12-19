"""مراجعة ١٨/١٢ (جولة ثالثة) — مستندات المخزون والتسويات.

البحوث المغطاة:
١) تعديل تسوية مرحّلة عبر الـAPI (فرعًا/تاريخًا/بنودًا) كان يمر.
٢) لا مخزن على مستند التسوية: عجز مخزن بعينه كان يُخصم من الافتراضي أولًا.
٣) لا عكس رسمي: التسوية المعاكسة تترك 5200 و4200 متقابلين.
٤) لا تصنيف سبب (تلف/فاقد/عجز جرد).
٦) زيادة بتكلفة صفر تدخل المخزون بلا قيد ثم تُباع بتكلفة صفر.
٧) رسالة مرتجع المسودة المانع لعكس الفاتورة بلا معرّف (ثم صار العكس
   يمرّ أصلًا — L-038 — والاختبار يثبت أن المسودة تبقى بلا أثر).
٨) مصدر قيد التسوية معرّف رقمي داخلي لا رقم المستند.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import JournalEntry
from partners.services import create_customer_with_opening
from retail.costing import receive_stock
from retail.models import Product, SalesInvoice, SalesInvoiceLine, SalesReturn, Stock, StockAdjustment
from retail.models import StockAdjustmentLine
from retail.services import post_sales_invoice, post_stock_adjustment, reverse_stock_adjustment
from retail.tests import make_company
from warehouses.models import Warehouse


class AdjustmentDocumentTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.today = datetime.date.today()
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل", opening_balance=0)
        cls.w1 = Warehouse.objects.create(
            company=cls.company, branch=cls.branch, code="A1", name="مخزن أ", is_default=True
        )
        cls.w2 = Warehouse.objects.create(company=cls.company, branch=cls.branch, code="B1", name="مخزن ب")
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف",
            sku="DOC-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("90"),
            tax_rate=Decimal("0"),
            cost_method="FIFO",
        )
        cls.free_product = Product.objects.create(
            company=cls.company,
            name="صنف بلا سعر",
            sku="DOC-FREE",
            purchase_price=Decimal("0"),
            sale_price=Decimal("90"),
            tax_rate=Decimal("0"),
            cost_method="FIFO",
        )
        receive_stock(
            company=cls.company,
            branch=cls.branch,
            product=cls.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("50"),
            source_type="test",
            source_id="doc-recv-a",
            warehouse=cls.w1,
        )
        # مخزن ب: 3 وحدات بتكلفة 70 (تلفها 210 كما في البلاغ).
        receive_stock(
            company=cls.company,
            branch=cls.branch,
            product=cls.product,
            quantity=Decimal("3"),
            unit_cost=Decimal("70"),
            source_type="test",
            source_id="doc-recv-b",
            warehouse=cls.w2,
        )
        cls._seq = 0

    def setUp(self):
        self.product.refresh_from_db()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _adjustment(self, product=None, counted="0", system="0", **kwargs):
        self._seq += 1
        adjustment = StockAdjustment.objects.create(
            company=self.company,
            branch=self.branch,
            number=f"ADJ-DOC-{self._seq}",
            adjustment_date=self.today,
            **kwargs,
        )
        StockAdjustmentLine.objects.create(
            adjustment=adjustment,
            product=product or self.product,
            system_quantity=Decimal(system),
            counted_quantity=Decimal(counted),
        )
        return adjustment

    def _qty(self, warehouse, product=None):
        row = Stock.objects.filter(branch=self.branch, warehouse=warehouse, product=product or self.product).first()
        return row.quantity if row is not None else Decimal("0")

    # ---------------------------------------------------------------- (١)
    def test_patch_of_a_posted_adjustment_is_rejected_by_the_api(self):
        adjustment = self._adjustment(counted="0", system="3", warehouse=self.w2, reason_kind="DAMAGE")
        post_stock_adjustment(adjustment, created_by=self.user)

        response = self.client.patch(
            f"/api/retail/adjustments/{adjustment.pk}/",
            {"notes": "محاولة تعديل"},
            format="json",
        )

        self.assertEqual(response.status_code, 400)
        adjustment.refresh_from_db()
        self.assertEqual(adjustment.notes, "")

    def test_model_refuses_moving_a_posted_adjustment_to_another_branch(self):
        from core.models import Branch

        other = Branch.objects.create(company=self.company, name="فرع آخر")
        adjustment = self._adjustment(counted="0", system="3", warehouse=self.w2)
        post_stock_adjustment(adjustment, created_by=self.user)

        adjustment.branch = other
        with self.assertRaisesMessage(ValueError, "مرحّلة"):
            adjustment.save()

    def test_editing_a_draft_lines_via_the_api_works_and_recomputes_the_book_quantity(self):
        adjustment = self._adjustment(counted="5", system="10")
        self.assertEqual(adjustment.lines.get().system_quantity, Decimal("10.000"))

        response = self.client.patch(
            f"/api/retail/adjustments/{adjustment.pk}/",
            {
                "lines": [
                    {
                        "product": self.product.pk,
                        "counted_quantity": "8",
                    }
                ]
            },
            format="json",
        )

        self.assertEqual(response.status_code, 200, response.content)
        line = adjustment.lines.get()
        self.assertEqual(line.counted_quantity, Decimal("8.000"))
        self.assertEqual(line.system_quantity, Decimal("13.000"))  # 10 في أ + 3 في ب

    # ---------------------------------------------------------------- (٢)
    def test_shortage_is_taken_from_the_document_warehouse_only(self):
        adjustment = self._adjustment(counted="0", system="3", warehouse=self.w2, reason_kind="DAMAGE")

        post_stock_adjustment(adjustment, created_by=self.user)

        self.assertEqual(self._qty(self.w1), Decimal("10.000"))
        self.assertEqual(self._qty(self.w2), Decimal("0.000"))
        line = adjustment.lines.get()
        self.assertEqual(line.unit_cost, Decimal("70.0000"))
        self.assertEqual(adjustment.journal_entry.lines.get(account__code="5200").debit, Decimal("210.00"))

    def test_shortage_beyond_the_warehouse_balance_is_rejected_naming_it(self):
        # العجز 4 ورصيد المخزن ب 3: يُرفض ولا يُخصم من مخزن آخر.
        adjustment = self._adjustment(counted="-1", system="3", warehouse=self.w2)

        with self.assertRaisesMessage(ValueError, "B1"):
            post_stock_adjustment(adjustment, created_by=self.user)

        self.assertEqual(self._qty(self.w1), Decimal("10.000"))
        self.assertEqual(self._qty(self.w2), Decimal("3.000"))

    # ---------------------------------------------------------------- (٣)
    def test_official_reversal_restores_stock_and_reverses_the_journal(self):
        adjustment = self._adjustment(counted="0", system="3", warehouse=self.w2, reason_kind="DAMAGE")
        post_stock_adjustment(adjustment, created_by=self.user)
        original_entry = adjustment.journal_entry

        reverse_stock_adjustment(adjustment, user=self.user, reason="تسوية خاطئة")

        adjustment.refresh_from_db()
        original_entry.refresh_from_db()
        self.assertEqual(adjustment.status, StockAdjustment.Status.REVERSED)
        self.assertTrue(StockAdjustment.objects.filter(reversal_of=adjustment).exists())
        self.assertEqual(original_entry.status, JournalEntry.Status.REVERSED)
        self.assertEqual(self._qty(self.w2), Decimal("3.000"))
        self.assertEqual(self._qty(self.w1), Decimal("10.000"))

    def test_reversal_of_a_gain_takes_the_quantity_back_out(self):
        adjustment = self._adjustment(counted="15", system="10", warehouse=self.w1)
        post_stock_adjustment(adjustment, created_by=self.user)
        self.assertEqual(self._qty(self.w1), Decimal("15.000"))

        reverse_stock_adjustment(adjustment, user=self.user, reason="تصحيح")

        self.assertEqual(self._qty(self.w1), Decimal("10.000"))

    def test_reversing_twice_is_rejected(self):
        adjustment = self._adjustment(counted="0", system="3", warehouse=self.w2)
        post_stock_adjustment(adjustment, created_by=self.user)
        reverse_stock_adjustment(adjustment, user=self.user, reason="تصحيح")

        with self.assertRaisesMessage(ValueError, "معكوسة بالفعل"):
            reverse_stock_adjustment(adjustment, user=self.user, reason="تصحيح")

    def test_reverse_endpoint_returns_the_reversed_document(self):
        adjustment = self._adjustment(counted="0", system="3", warehouse=self.w2)
        post_stock_adjustment(adjustment, created_by=self.user)

        response = self.client.post(
            f"/api/retail/adjustments/{adjustment.pk}/reverse/", {"reason": "خطأ"}, format="json"
        )

        # شجرة الدمج تُنشئ مستند عكس مرتبطًا (201) وتعلّم الأصل REVERSED.
        self.assertIn(response.status_code, (200, 201), response.content)
        adjustment.refresh_from_db()
        self.assertEqual(adjustment.status, StockAdjustment.Status.REVERSED)

    # ---------------------------------------------------------------- (٤)
    def test_reason_kind_is_stored_and_shown_in_the_journal_description(self):
        adjustment = self._adjustment(counted="0", system="3", warehouse=self.w2, reason_kind="DAMAGE")

        post_stock_adjustment(adjustment, created_by=self.user)

        adjustment.refresh_from_db()
        self.assertEqual(adjustment.reason_kind, "DAMAGE")
        self.assertIn("تلف", adjustment.journal_entry.description)

    # ---------------------------------------------------------------- (٦)
    def test_gain_with_unknown_unit_cost_is_rejected(self):
        adjustment = self._adjustment(product=self.free_product, counted="5", system="0", warehouse=self.w1)

        with self.assertRaisesMessage(ValueError, "بلا تكلفة معروفة"):
            post_stock_adjustment(adjustment, created_by=self.user)

        self.assertEqual(self._qty(self.w1, self.free_product), Decimal("0"))

    def test_gain_with_an_explicit_unit_cost_posts(self):
        adjustment = self._adjustment(product=self.free_product, counted="5", system="0", warehouse=self.w1)
        line = adjustment.lines.get()
        line.unit_cost = Decimal("40")
        line.save(update_fields=["unit_cost"])

        post_stock_adjustment(adjustment, created_by=self.user)

        self.assertEqual(self._qty(self.w1, self.free_product), Decimal("5.000"))
        self.assertEqual(adjustment.journal_entry.lines.get(account__code="1200").debit, Decimal("200.00"))

    # ---------------------------------------------------------------- (٨)
    def test_journal_source_is_the_document_number(self):
        adjustment = self._adjustment(counted="0", system="3", warehouse=self.w2)

        post_stock_adjustment(adjustment, created_by=self.user)

        self.assertEqual(adjustment.journal_entry.source_type, "stock_adjustment")
        self.assertEqual(adjustment.journal_entry.source_id, adjustment.number)

    # ---------------------------------------------------------------- (٧)
    def test_draft_return_message_names_the_blocking_document(self):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number="INV-DOC-1",
            invoice_date=self.today,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("2"),
            unit_price=Decimal("90"),
            tax_rate=Decimal("0"),
        )
        post_sales_invoice(invoice, created_by=self.user)
        draft_return = SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            sales_invoice=invoice,
            return_date=self.today,
        )

        from retail.services import reverse_sales_invoice

        # L-038: المسودة لا تمنع العكس (بلا قيد ولا حركة مخزون)، وتبقى كما هي.
        reverse_sales_invoice(invoice, created_by=self.user)
        invoice.refresh_from_db()
        draft_return.refresh_from_db()
        self.assertEqual(invoice.status, SalesInvoice.Status.REVERSED)
        self.assertEqual(draft_return.status, SalesReturn.Status.DRAFT)
