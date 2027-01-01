"""سيناريو الصنف المكرر على سطرين في أمر بيع واحد — فئة العيوب (١).

العيب الذي كشفه المالك بقراءة الكود (٣١ ديسمبر): الفاتورة تحمل رابط
`sales_order_line`، لكن ترحيلها كان يجمع تكلفة الجزء المسلَّم من **كل**
سطور الأمر التي تحمل نفس المنتج (قاموس `order_lines_by_product`)، فيأخذ
تكلفة سطر آخر للصنف نفسه. وبالمثل كان عكس الفاتورة يحرّر الكمية المسلَّمة
المفوترة من أول سطر يطابق المنتج لا من السطر المربوط.

الاختبار يثبت أن التكلفة والكميات تتبعان الرابط، وأن حالة الخطأ (أخذ
تكلفة السطر الآخر) تفشل بصوت عالٍ إن عادت.

بيانات السيناريو: أمر بيع فيه سطران لنفس الصنف —
  سطر أ: ٥ وحدات، تكلفة تسليمها ١٠ للوحدة (إجمالي ٥٠)
  سطر ب: ٥ وحدات، تكلفة تسليمها ٢٠ للوحدة (إجمالي ١٠٠)
وهذان الرقمان هما ما يكتبه `post_delivery_note` على بند الأمر
(`delivered_quantity` / `delivered_cost`) عند التسليم.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.models import JournalEntry
from accounting.services import effective_journal_lines
from partners.services import create_customer_with_opening
from retail.costing import receive_stock
from retail.models import (
    DeliveryNote,
    DeliveryNoteLine,
    Product,
    SalesInvoice,
    SalesOrder,
    SalesOrderLine,
)
from retail.services import (
    convert_order_to_invoice,
    post_delivery_note,
    post_sales_invoice,
    reverse_sales_invoice,
)
from retail.tests import make_company, submit_and_approve_invoice
from retail.tests_bundle_b import BundleBBase


class DuplicateOrderLineCostTests(BundleBBase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.product.tax_rate = Decimal("0")
        cls.product.save(update_fields=["tax_rate"])

    def setUp(self):
        super().setUp()
        self.order = SalesOrder.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            order_date=self.today,
            status=SalesOrder.Status.CONFIRMED,
        )
        # السطران بنفس الصنف وبسعر بيع واحد — الفرق في تكلفة التسليم وحدها.
        self.line_a = SalesOrderLine.objects.create(
            order=self.order,
            product=self.product,
            quantity=Decimal("5"),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        self.line_b = SalesOrderLine.objects.create(
            order=self.order,
            product=self.product,
            quantity=Decimal("5"),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        # ما يكتبه إذن التسليم: سطر أ مسلَّم بـ١٠/وحدة، سطر ب مسلَّم بـ٢٠/وحدة.
        self.line_a.delivered_quantity = Decimal("5")
        self.line_a.delivered_cost = Decimal("50.00")
        self.line_a.save(update_fields=["delivered_quantity", "delivered_cost"])
        self.line_b.delivered_quantity = Decimal("5")
        self.line_b.delivered_cost = Decimal("100.00")
        self.line_b.save(update_fields=["delivered_quantity", "delivered_cost"])

    def _invoice_linked_to(self, order_line, quantity="5"):
        """فاتورة بند واحد مرتبطة صراحةً بسطر الأمر المطلوب.

        الفاتورة تُنشأ مستقلة ثم تُربط بالأمر وبالسطر يدويًا: الإنشاء من
        الأمر عبر الواجهة يحرّك حجوزات الأمر و«المسلَّم المفوتر» قبل
        الترحيل، فيصل الترحيل وقد استُهلكت كمية السطر الخطأ سلفًا — وهذا
        بالضبط ما كان يخفي العيب ويجعل التست يمرّ على main. الربط اليدوي
        يعزل قرار الترحيل وحده: أي سطر يأخذ تكلفته؟
        """
        resp = self.client.post(
            "/api/retail/invoices/",
            {
                "branch": self.branch.pk,
                "customer": self.customer.pk,
                "payment_method": "CREDIT",
                "invoice_date": self.today,
                "lines": [{"product": self.product.pk, "quantity": quantity, "unit_price": "100", "tax_rate": "0"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice = SalesInvoice.objects.get(pk=resp.data["id"])
        line = invoice.lines.first()
        line.sales_order_line = order_line
        line.save(update_fields=["sales_order_line"])
        invoice.sales_order = self.order
        invoice.save(update_fields=["sales_order"])
        # كل الكمية مسلَّمة ولم تُفوتر بعد: لا شيء استُهلك من «المسلَّم المفوتر».
        SalesOrderLine.objects.filter(order=self.order).update(delivered_invoiced_quantity=Decimal("0"))
        submit_and_approve_invoice(self.client, invoice.pk, self.approver)
        self.client.force_authenticate(user=self.user)
        return invoice

    def _post(self, invoice):
        resp = self.client.post(f"/api/retail/invoices/{invoice.pk}/post/")
        self.assertEqual(resp.status_code, 200, resp.content)
        invoice.refresh_from_db()
        return invoice

    def _entry_lines(self, invoice):
        entry = JournalEntry.objects.get(pk=invoice.journal_entry_id)
        return {l.account.code: (l.debit, l.credit) for l in entry.lines.all()}

    def test_invoice_cost_follows_the_linked_line_not_the_product(self):
        """فاتورة على السطر ب تكلّف ١٠٠ (٢٠×٥) لا ٥٠ (١٠×٥)."""
        invoice = self._post(self._invoice_linked_to(self.line_b))
        line = invoice.lines.first()
        self.assertEqual(line.delivered_quantity, Decimal("5"))
        self.assertEqual(line.delivered_cogs, Decimal("100.00"))
        self.assertEqual(line.cogs_amount, Decimal("100.00"))
        # ١٢١٠ يُخفَّض بتكلفة السطر المسلَّم المفوتر وحده.
        self.assertEqual(self._entry_lines(invoice)["1210"][1], Decimal("100.00"))
        # الكمية المفوترة من المسلَّم تُقيَّد على السطر المربوط وحده.
        self.line_a.refresh_from_db()
        self.line_b.refresh_from_db()
        self.assertEqual(self.line_b.delivered_invoiced_quantity, Decimal("5"))
        self.assertEqual(self.line_a.delivered_invoiced_quantity, Decimal("0"))

    def test_wrong_line_cost_fails_loudly(self):
        """لو أُخذت تكلفة السطر أ (٥٠) بدل ب (١٠٠) يسقط الاختبار بالرقمين."""
        invoice = self._post(self._invoice_linked_to(self.line_b))
        line = invoice.lines.first()
        self.assertNotEqual(
            line.cogs_amount,
            Decimal("50.00"),
            "تكلفة الفاتورة أُخذت من سطر آخر لنفس الصنف — العيب الأصلي عاد.",
        )

    def test_reversal_releases_the_linked_line_only(self):
        """عكس الفاتورة يحرّر «المسلَّم المفوتر» من السطر المربوط وحده."""
        invoice = self._post(self._invoice_linked_to(self.line_b))
        reverse_sales_invoice(invoice, created_by=self.user)
        self.line_a.refresh_from_db()
        self.line_b.refresh_from_db()
        self.assertEqual(self.line_b.delivered_invoiced_quantity, Decimal("0"))
        self.assertEqual(self.line_a.delivered_invoiced_quantity, Decimal("0"))

    def test_reinvoicing_after_reversal_charges_the_same_line_cost(self):
        """عكس ثم إعادة فوترة: التكلفة تبقى تكلفة السطر المربوط (١٠٠) لا غيره."""
        first = self._post(self._invoice_linked_to(self.line_b))
        reverse_sales_invoice(first, created_by=self.user)
        self.line_b.refresh_from_db()
        self.line_b.delivered_quantity = Decimal("5")
        self.line_b.delivered_cost = Decimal("100.00")
        self.line_b.save(update_fields=["delivered_quantity", "delivered_cost"])
        second = self._post(self._invoice_linked_to(self.line_b))
        self.assertEqual(second.lines.first().delivered_cogs, Decimal("100.00"))
        self.assertEqual(self._entry_lines(second)["1210"][1], Decimal("100.00"))


# ---------------------------------------------------------------------------
# الحالة الحتمية (كتبها وكيل الإصلاح وتحققت على main وعلى الفرع):
# البند المفوتر لم يُسلَّم، وبند آخر بنفس الصنف سُلِّم.
# ---------------------------------------------------------------------------


def gl(company, code):
    rows = effective_journal_lines(company).filter(account__code=code)
    return sum((row.debit - row.credit for row in rows), Decimal("0"))


class UndeliveredLineCostTests(TestCase):
    def test_invoice_of_an_undelivered_line_is_not_costed_from_another_lines_delivery(self):
        company, branch, user = make_company()
        customer = create_customer_with_opening(company=company, name="عميل", opening_balance=0)
        today = datetime.date.today()
        product = Product.objects.create(
            company=company,
            name="صنف مكرر",
            sku="COV-UND-1",
            purchase_price=Decimal("10"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
            tax_rate=Decimal("0"),
        )
        order = SalesOrder.objects.create(
            company=company,
            branch=branch,
            customer=customer,
            number="SO-COV-UND",
            order_date=today,
            status=SalesOrder.Status.CONFIRMED,
        )
        line_a = SalesOrderLine.objects.create(
            order=order, product=product, quantity=Decimal("5"), unit_price=Decimal("100"), tax_rate=Decimal("0")
        )
        line_b = SalesOrderLine.objects.create(
            order=order, product=product, quantity=Decimal("5"), unit_price=Decimal("100"), tax_rate=Decimal("0")
        )
        # السطر الأول فقط مسلَّم: ٥ × ١٠.
        receive_stock(
            company=company,
            branch=branch,
            product=product,
            quantity=Decimal("5"),
            unit_cost=Decimal("10"),
            source_type="test",
            source_id="cov-a",
        )
        note = DeliveryNote.objects.create(
            company=company, branch=branch, sales_order=order, number="DN-COV-1", delivery_date=today
        )
        DeliveryNoteLine.objects.create(delivery_note=note, order_line=line_a, product=product, quantity=Decimal("5"))
        post_delivery_note(note, created_by=user)
        # بضاعة السطر الثاني في المخزن: ٥ × ٢٠، لم تُسلَّم.
        receive_stock(
            company=company,
            branch=branch,
            product=product,
            quantity=Decimal("5"),
            unit_cost=Decimal("20"),
            source_type="test",
            source_id="cov-b",
        )
        before_1210 = gl(company, "1210")
        before_1200 = gl(company, "1200")

        invoice = convert_order_to_invoice(order, created_by=user, line_quantities={line_b.pk: "5"})
        post_sales_invoice(invoice, created_by=user)

        line = invoice.lines.get()
        self.assertEqual(line.sales_order_line_id, line_b.pk)
        self.assertEqual(line.delivered_quantity, Decimal("0"))
        self.assertEqual(line.delivered_cogs, Decimal("0"))
        self.assertEqual(line.cogs_amount, Decimal("100"))
        self.assertEqual(gl(company, "1210"), before_1210)
        self.assertEqual(gl(company, "1200"), before_1200 - Decimal("100"))
        line_a.refresh_from_db()
        line_b.refresh_from_db()
        self.assertEqual(line_a.delivered_invoiced_quantity, Decimal("0"))
        self.assertEqual(line_b.delivered_invoiced_quantity, Decimal("0"))
