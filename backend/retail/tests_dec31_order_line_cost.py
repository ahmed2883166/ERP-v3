"""تكلفة الجزء المسلَّم وتحرير «المسلَّم المُفوتر» يمشيان على رابط بند أمر البيع.

العيب: بند الفاتورة يحمل رابط سطر الأمر (`sales_order_line`)، لكن مسار الترحيل
كان يجمع بنود الأمر **بالمنتج** ويمشي عليها بترتيب قراءتها، فيُكلَّف بند
الفاتورة من بند آخر لنفس الصنف (تكلفة بضاعة مباعة وحركة 1210 على البند الخطأ)،
ومسار العكس كان يحرّر «المسلَّم المُفوتر» من بند آخر أيضًا، فتقع الفاتورة
التالية على حالة مسلَّم/مفوتر خطأ.

الاختبارات هنا تُعيد الحالة على السطرين معًا: أي ترتيب تقرأ به القاعدة بنود
الأمر، أحد السطرين يُكلَّف من تكلفة الآخر قبل الإصلاح — فالسيناريو لا يعتمد
على ترتيب قراءة غير مضمون.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import effective_journal_lines
from partners.services import create_customer_with_opening
from retail.costing import receive_stock
from retail.models import DeliveryNote, DeliveryNoteLine, Product, SalesInvoice, SalesOrder, SalesOrderLine
from retail.services import (
    convert_order_to_invoice,
    post_delivery_note,
    post_sales_invoice,
    reverse_sales_invoice,
)
from retail.tests import make_company


def gl(company, code):
    rows = effective_journal_lines(company).filter(account__code=code)
    return sum((row.debit - row.credit for row in rows), Decimal("0"))


class OrderLineCostLinkTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.customer = create_customer_with_opening(company=self.company, name="عميل تكلفة", opening_balance=0)
        self.today = datetime.date.today()
        self.product = Product.objects.create(
            company=self.company,
            name="صنف مكرر بتكلفتين",
            sku="COST-LINK-1",
            purchase_price=Decimal("10"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
            tax_rate=Decimal("0"),
        )
        self.orders = 0

    # ————— أدوات —————
    def _new_order(self):
        """أمر بيع بسطرين لنفس الصنف: السطر الأول ٥، والثاني ٥."""
        self.orders += 1
        order = SalesOrder.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number=f"SO-COST-{self.orders}",
            order_date=self.today,
            status=SalesOrder.Status.CONFIRMED,
        )
        line_a = SalesOrderLine.objects.create(
            order=order, product=self.product, quantity=Decimal("5"), unit_price=Decimal("100"), tax_rate=Decimal("0")
        )
        line_b = SalesOrderLine.objects.create(
            order=order, product=self.product, quantity=Decimal("5"), unit_price=Decimal("100"), tax_rate=Decimal("0")
        )
        return order, line_a, line_b

    def _buy(self, quantity, unit_cost, ref):
        """طبقة تكلفة جديدة بالشراء؛ التسليم يصرفها FIFO بترتيبها."""
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal(quantity),
            unit_cost=Decimal(unit_cost),
            source_type="test",
            source_id=ref,
        )

    def _deliver(self, order, order_line, quantity, number):
        note = DeliveryNote.objects.create(
            company=self.company,
            branch=self.branch,
            sales_order=order,
            number=number,
            delivery_date=self.today,
        )
        DeliveryNoteLine.objects.create(
            delivery_note=note, order_line=order_line, product=self.product, quantity=Decimal(quantity)
        )
        post_delivery_note(note, created_by=self.user)

    def _invoice_and_post(self, order, order_line, quantity):
        invoice = convert_order_to_invoice(order, created_by=self.user, line_quantities={order_line.pk: quantity})
        post_sales_invoice(invoice, created_by=self.user)
        return SalesInvoice.objects.get(pk=invoice.pk)

    def _deliver_both(self, order, line_a, line_b):
        """السطر الأول مسلَّم بتكلفة ١٠/وحدة، والثاني بتكلفة ٢٠/وحدة.

        الترتيب مقصود: السطر الثاني (٢٠) يُسلَّم أولًا فيأخذ الطبقة الأولى.
        """
        self._buy("5", "20", f"layer-b-{order.pk}")
        self._deliver(order, line_b, "5", f"DN-B-{order.pk}")
        self._buy("5", "10", f"layer-a-{order.pk}")
        self._deliver(order, line_a, "5", f"DN-A-{order.pk}")
        line_a.refresh_from_db()
        line_b.refresh_from_db()

    # ————— العيب الأول: تكلفة الجزء المسلَّم —————
    def test_invoice_cost_follows_the_linked_order_line(self):
        """فاتورة سطر واحد تُكلَّف من تكلفة **بندها** لا من بند آخر لنفس الصنف:
        سطر ٥ وحدات بتكلفة ١٠ يُكلَّف ٥٠، وسطر ٥ وحدات بتكلفة ٢٠ يُكلَّف ١٠٠."""
        for index, (label, expected) in enumerate((("first", Decimal("50")), ("second", Decimal("100")))):
            with self.subTest(order_line=label):
                order, line_a, line_b = self._new_order()
                self._deliver_both(order, line_a, line_b)
                invoiced_line = line_a if index == 0 else line_b
                self.assertEqual(line_a.delivered_cost, Decimal("50"))
                self.assertEqual(line_b.delivered_cost, Decimal("100"))
                before_1210 = gl(self.company, "1210")
                before_cogs = gl(self.company, "5000")

                invoice = self._invoice_and_post(order, invoiced_line, "5")

                line = invoice.lines.get()
                self.assertEqual(line.sales_order_line_id, invoiced_line.pk)
                self.assertEqual(line.delivered_quantity, Decimal("5"))
                # ١٠٠ قبل الإصلاح حين يُقرأ بند آخر أولًا (٥ × ١٠).
                self.assertEqual(line.delivered_cogs, expected)
                self.assertEqual(line.cogs_amount, expected)
                # ١٢١٠ يُخفَّض بتكلفة البند نفسه، و٥٠٠٠ يحملها.
                self.assertEqual(gl(self.company, "1210"), before_1210 - expected)
                self.assertEqual(gl(self.company, "5000"), before_cogs + expected)
                # التحميل على بند الأمر الصحيح: البند الآخر ما زال غير مفوتر.
                other = line_b if index == 0 else line_a
                invoiced_line.refresh_from_db()
                other.refresh_from_db()
                self.assertEqual(invoiced_line.delivered_invoiced_quantity, Decimal("5"))
                self.assertEqual(other.delivered_invoiced_quantity, Decimal("0"))

    def test_invoice_of_an_undelivered_line_is_not_costed_from_another_lines_delivery(self):
        """بند لم يُسلَّم: تكلفته من المخزون (1200) لا من بضاعة بند آخر مسلَّمة (1210).

        هذه الحالة لا تعتمد على ترتيب قراءة بنود الأمر: أي بند يُقرأ أولًا،
        البند المفوتر نفسه لا كمية مسلَّمة له، فأي تحميل من 1210 تحميل من
        بند آخر — والتكلفة الصحيحة ٥ × ٢٠ من المخزون.
        """
        order, line_a, line_b = self._new_order()
        self._buy("5", "10", "layer-a")
        self._deliver(order, line_a, "5", "DN-UND-1")
        # بضاعة البند غير المسلَّم: طبقة ٥ × ٢٠.
        self._buy("5", "20", "stock-b")
        line_a.refresh_from_db()
        line_b.refresh_from_db()
        before_1210 = gl(self.company, "1210")
        before_1200 = gl(self.company, "1200")

        invoice = self._invoice_and_post(order, line_b, "5")

        line = invoice.lines.get()
        self.assertEqual(line.sales_order_line_id, line_b.pk)
        self.assertEqual(line.delivered_quantity, Decimal("0"))
        self.assertEqual(line.delivered_cogs, Decimal("0"))
        self.assertEqual(line.cogs_amount, Decimal("100"))
        self.assertEqual(gl(self.company, "1210"), before_1210)
        self.assertEqual(gl(self.company, "1200"), before_1200 - Decimal("100"))
        line_a.refresh_from_db()
        line_b.refresh_from_db()
        self.assertEqual(line_a.delivered_invoiced_quantity, Decimal("0"))
        self.assertEqual(line_b.delivered_invoiced_quantity, Decimal("0"))

    # ————— العيب الثاني: تحرير الكمية عند العكس —————
    def test_reversal_releases_the_delivered_quantity_of_the_linked_line_only(self):
        """كل سطر مسلَّم ومفوتر: عكس فاتورة سطر يحرّر ذلك السطر وحده."""
        for index, label in enumerate(("first", "second")):
            with self.subTest(reversed_line=label):
                order, line_a, line_b = self._new_order()
                self._deliver_both(order, line_a, line_b)
                reversed_line = line_a if index == 0 else line_b
                other = line_b if index == 0 else line_a
                invoices = {
                    line_a.pk: self._invoice_and_post(order, line_a, "5"),
                    line_b.pk: self._invoice_and_post(order, line_b, "5"),
                }
                invoice_reversed = invoices[reversed_line.pk]
                line_a.refresh_from_db()
                line_b.refresh_from_db()
                self.assertEqual(line_a.delivered_invoiced_quantity, Decimal("5"))
                self.assertEqual(line_b.delivered_invoiced_quantity, Decimal("5"))

                reverse_sales_invoice(invoice_reversed, created_by=self.user, reason="عكس لاختبار التحرير")

                reversed_line.refresh_from_db()
                other.refresh_from_db()
                self.assertEqual(reversed_line.delivered_invoiced_quantity, Decimal("0"))
                self.assertEqual(other.delivered_invoiced_quantity, Decimal("5"))
                self.assertEqual(reversed_line.invoiced_quantity, Decimal("0"))
                self.assertEqual(other.invoiced_quantity, Decimal("5"))

    def test_reversal_releases_a_legacy_amount_left_on_another_line(self):
        """فاتورة رحّلتها النسخة القديمة: مبلغ «المسلَّم المُفوتر» محمّل على بند
        آخر لنفس الصنف. العكس يحرّره (وإلا بقي محمّلًا أبدًا) وإعادة الفوترة تعمل."""
        order, line_a, line_b = self._new_order()
        self._deliver_both(order, line_a, line_b)
        invoice_b = self._invoice_and_post(order, line_b, "5")
        # شكل البيانات قبل الإصلاح: الفاتورة تشير إلى السطر الثاني، والمبلغ
        # المحمّل وقع على السطر الأول (المطابقة بالمنتج).
        line_a.delivered_invoiced_quantity = Decimal("5")
        line_a.save(update_fields=["delivered_invoiced_quantity"])
        line_b.delivered_invoiced_quantity = Decimal("0")
        line_b.save(update_fields=["delivered_invoiced_quantity"])

        reverse_sales_invoice(invoice_b, created_by=self.user, reason="عكس فاتورة قديمة")
        line_a.refresh_from_db()
        line_b.refresh_from_db()
        self.assertEqual(line_a.delivered_invoiced_quantity, Decimal("0"))
        self.assertEqual(line_b.delivered_invoiced_quantity, Decimal("0"))

        # إعادة الفوترة تعمل: لا كمية مسلَّمة عالقة على بند آخر.
        reinvoice = self._invoice_and_post(order, line_b, "5")
        line = reinvoice.lines.get()
        self.assertEqual(line.sales_order_line_id, line_b.pk)
        self.assertEqual(line.delivered_cogs, Decimal("100"))
        line_a.refresh_from_db()
        line_b.refresh_from_db()
        self.assertEqual(line_b.delivered_invoiced_quantity, Decimal("5"))
        self.assertEqual(line_a.delivered_invoiced_quantity, Decimal("0"))

    # ————— السيناريو الكامل —————
    def test_deliver_invoice_reverse_reinvoice_keeps_each_line_on_its_own_cost(self):
        """تسليم جزئي + فوترة جزئية لأحد السطرين + عكس + إعادة فوترة: كل كمية
        وكل تكلفة تبقى على بندها في كل خطوة."""
        order, line_a, line_b = self._new_order()
        # التسليم: السطر الأول كامل (٥ بتكلفة ١٠)، الثاني جزئي (٣ بتكلفة ٢٠).
        self._buy("5", "10", "layer-a")
        self._deliver(order, line_a, "5", "DN-CHAIN-1")
        self._buy("5", "20", "layer-b")
        self._deliver(order, line_b, "3", "DN-CHAIN-2")
        line_a.refresh_from_db()
        line_b.refresh_from_db()
        self.assertEqual(line_a.delivered_quantity, Decimal("5"))
        self.assertEqual(line_b.delivered_quantity, Decimal("3"))

        # فوترة جزئية: ٢ من كل سطر، كل واحدة بتكلفة بندها.
        invoice_a = self._invoice_and_post(order, line_a, "2")
        self.assertEqual(invoice_a.lines.get().delivered_cogs, Decimal("20"))
        invoice_b = self._invoice_and_post(order, line_b, "2")
        self.assertEqual(invoice_b.lines.get().delivered_cogs, Decimal("40"))
        for line, invoiced in ((line_a, Decimal("2")), (line_b, Decimal("2"))):
            line.refresh_from_db()
            self.assertEqual(line.invoiced_quantity, invoiced)
            self.assertEqual(line.delivered_invoiced_quantity, invoiced)

        # عكس فاتورة السطر الثاني: يحرّره وحده ويُبقي الأول محمّلًا بكميته.
        reverse_sales_invoice(invoice_b, created_by=self.user, reason="عكس لإعادة الفوترة")
        line_a.refresh_from_db()
        line_b.refresh_from_db()
        self.assertEqual(line_b.delivered_invoiced_quantity, Decimal("0"))
        self.assertEqual(line_a.delivered_invoiced_quantity, Decimal("2"))
        self.assertEqual(line_b.invoiced_quantity, Decimal("0"))
        self.assertEqual(line_a.invoiced_quantity, Decimal("2"))
        self.assertEqual(line_a.delivered_quantity, Decimal("5"))
        self.assertEqual(line_b.delivered_quantity, Decimal("3"))

        # إعادة الفوترة: ٣ وحدات من السطر الثاني بتكلفته هو (٣ × ٢٠).
        reinvoice = self._invoice_and_post(order, line_b, "3")
        line = reinvoice.lines.get()
        self.assertEqual(line.sales_order_line_id, line_b.pk)
        self.assertEqual(line.delivered_quantity, Decimal("3"))
        self.assertEqual(line.delivered_cogs, Decimal("60"))
        line_a.refresh_from_db()
        line_b.refresh_from_db()
        self.assertEqual(line_b.delivered_invoiced_quantity, Decimal("3"))
        self.assertEqual(line_a.delivered_invoiced_quantity, Decimal("2"))
        self.assertEqual(line_b.invoiced_quantity, Decimal("3"))
        self.assertEqual(line_a.invoiced_quantity, Decimal("2"))
        order.refresh_from_db()
        self.assertNotEqual(order.status, SalesOrder.Status.INVOICED)
