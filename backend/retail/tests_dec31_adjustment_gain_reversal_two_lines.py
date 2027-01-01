"""عكس تسوية زيادة بندين لنفس الصنف والمخزن (٣١ ديسمبر).

العكس كان يقرأ طبقات الزيادة لكل بند على حدة **قبل** أي خصم، ثم يخصم من
الكائنات نفسها التي قرأها: البند الثاني يكتب كمية قديمة فوق نتيجة الأول،
فيبقى في الطبقات جزء من الزيادة بينما رصيد المخزون نزل بالزيادة كلها —
كمية الطبقات لا تساوي الرصيد، والبيع اللاحق يكلّف من طبقة وهمية.

السيناريو: طبقة زيادة ٦ (بندان × ٣) ثم عكس التسوية كاملة ⇒ الرصيد ٠
والطبقات ٠، وبيع ٦ بعدها بتكلفة ٦٠٠ لا بتكلفة أقل.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from partners.services import create_customer_with_opening
from retail.models import Product, SalesInvoice, Stock, StockAdjustment, StockAdjustmentLine, StockCostLayer
from retail.services import post_sales_invoice, post_stock_adjustment, reverse_stock_adjustment
from retail.tests import make_company
from warehouses.models import Warehouse


class AdjustmentGainReversalTwoLinesTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.today = datetime.date.today()
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل", opening_balance=0)
        cls.warehouse = Warehouse.objects.create(
            company=cls.company, branch=cls.branch, code="G1", name="مخزن الزيادة", is_default=True
        )
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف زيادة",
            sku="GAIN-2L-1",
            purchase_price=Decimal("100"),
            sale_price=Decimal("150"),
            tax_rate=Decimal("0"),
            cost_method="FIFO",
        )

    def _two_line_gain(self):
        adjustment = StockAdjustment.objects.create(
            company=self.company,
            branch=self.branch,
            number="ADJ-GAIN-2L",
            adjustment_date=self.today,
            warehouse=self.warehouse,
        )
        for _ in range(2):
            StockAdjustmentLine.objects.create(
                adjustment=adjustment,
                product=self.product,
                system_quantity=Decimal("0"),
                counted_quantity=Decimal("3"),
                unit_cost=Decimal("100"),
            )
        post_stock_adjustment(adjustment, created_by=self.user)
        return adjustment

    def _stock_quantity(self):
        row = Stock.objects.filter(
            company=self.company, branch=self.branch, warehouse=self.warehouse, product=self.product
        ).first()
        return row.quantity if row is not None else Decimal("0")

    def _layer_quantity(self):
        return sum(
            (
                row.quantity
                for row in StockCostLayer.objects.filter(company=self.company, branch=self.branch, product=self.product)
            ),
            Decimal("0"),
        )

    def test_posting_two_gain_lines_adds_six_units_and_six_in_layers(self):
        self._two_line_gain()

        self.assertEqual(self._stock_quantity(), Decimal("6.000"))
        self.assertEqual(self._layer_quantity(), Decimal("6.000"), "الطبقات تساوي الرصيد بعد الترحيل")

    def test_reversing_two_gain_lines_empties_layers_with_the_stock(self):
        adjustment = self._two_line_gain()

        reverse_stock_adjustment(adjustment, user=self.user, reason="عكس الزيادة")

        self.assertEqual(self._stock_quantity(), Decimal("0.000"), "الرصيد نزل بالزيادة كلها")
        self.assertEqual(
            self._layer_quantity(),
            Decimal("0.000"),
            "طبقات FIFO يجب أن تنزل بالزيادة كلها — بقاء كمية يعني طبقة وهمية",
        )

    def test_sale_after_reversal_has_no_phantom_layer_cost(self):
        adjustment = self._two_line_gain()
        reverse_stock_adjustment(adjustment, user=self.user, reason="عكس الزيادة")
        # إعادة الرصيد بشراء حقيقي ٦ × ١٠٠، ثم بيع ٦: التكلفة ٦٠٠ لا أقل.
        from retail.costing import receive_stock

        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("6"),
            unit_cost=Decimal("100"),
            source_type="test",
            source_id="recv-after-reversal",
            warehouse=self.warehouse,
            created_by=self.user,
        )
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            invoice_date=self.today,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
        )
        invoice.lines.create(product=self.product, quantity=Decimal("6"), unit_price=Decimal("150"))
        post_sales_invoice(invoice, created_by=self.user)

        line = invoice.lines.get()
        self.assertEqual(line.cogs_amount, Decimal("600.00"), "التكلفة من الطبقات الحقيقية وحدها")


class AdjustmentPostsABalancedEntryTests(AdjustmentGainReversalTwoLinesTests):
    """كل تسوية مخزون مرحلة تطلع قيد يومية متوازن بتاريخها ومبلغها.

    الفحص كان في السيناريو يتخطى غياب القيد (`if balanced is not None`)،
    وبعد التشديد ظهر إن مفتاح البحث كان pk بينما الكود يقيّد برقم المستند.
    الاختبار ده يقفل الأمرين: القيد موجود ومتوازن، ومفتاحه رقم المستند.
    """

    def test_gain_adjustment_has_a_balanced_entry_on_its_date(self):
        from accounting.models import JournalEntry

        adjustment = self._two_line_gain()

        entry = JournalEntry.objects.get(
            company=self.company, source_type="stock_adjustment", source_id=adjustment.number
        )
        self.assertEqual(entry.entry_date, adjustment.adjustment_date)
        debit = sum((line.debit for line in entry.lines.all()), Decimal("0"))
        credit = sum((line.credit for line in entry.lines.all()), Decimal("0"))
        self.assertEqual(debit, credit, "القيد غير متوازن")
        # زيادة ٦ وحدات × ١٠٠ = ٦٠٠ على المخزون (1200).
        self.assertEqual(debit, Decimal("600.00"))
