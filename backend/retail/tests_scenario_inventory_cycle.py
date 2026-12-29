"""سيناريوهان شاملان لدورة المخزون: الأستاذ يقابل دفتر المخزون في كل مرحلة.

المراجعات فحصت الوحدات حتة حتة، لكن ما حدش شغّل الدورة كاملة وطابق
الأستاذ مع دفتر المخزون في الآخر. الملف ده بيعمل كده على شركة اختبار:

السيناريو ١ — شراء بحساب مخزون مخصص (١٢٥٠) + ضريبة غير قابلة للاسترداد
عبر إذن استلام، ثم بيع، ثم مرتجع بيع، ثم مطابقة:
    حساب المخزون المخصص = قيمة المخزون المتبقية فعلًا، والأستاذ متوازن،
    وقائمة الدخل تعكس الإيراد والتكلفة.

السيناريو ٢ — عجز جرد، ثم تسوية NRV، ثم بيع، ثم مرتجع، مع مطابقة رصيد
المخزون وحساباته المخصصة وقائمة الدخل **بعد كل مرحلة**.

كل الأرقام محسوبة يدويًا ومكتوبة في التعليقات؛ أي فرق يظهر هو فرق
حقيقي في البرنامج، لا في التست.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.models import ChartOfAccount
from accounting.services import effective_journal_lines, get_account, trial_balance
from core.services import create_fiscal_year
from partners.services import create_customer_with_opening, create_supplier_with_opening
from purchasing.models import (
    GoodsReceiptLine,
    GoodsReceiptNote,
    PurchaseInvoice,
    PurchaseInvoiceLine,
    PurchaseOrder,
    PurchaseOrderLine,
)
from purchasing.services import post_goods_receipt, post_purchase_invoice
from reports.services import income_statement
from retail.costing import stock_value
from retail.models import (
    InventoryValuationAssessment,
    Product,
    SalesInvoice,
    SalesInvoiceLine,
    SalesReturn,
    SalesReturnLine,
    Stock,
    StockCountLine,
    StockCountSession,
)
from retail.services import (
    approve_count_session,
    post_nrv_assessment,
    post_sales_invoice,
    post_sales_return,
    save_counted_quantities,
    start_count_session,
    submit_count_session,
)
from retail.tests import make_approver, make_company
from tax.services import seed_tax_codes
from warehouses.models import Warehouse

TODAY = datetime.date.today()


def money(value):
    return Decimal(str(value)).quantize(Decimal("0.01"))


class InventoryCycleBase(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.approver = make_approver(self.company, self.branch)
        create_fiscal_year(self.company, TODAY.year)
        self.supplier = create_supplier_with_opening(company=self.company, name="مورّد السيناريو", opening_balance=0)
        self.customer = create_customer_with_opening(company=self.company, name="عميل السيناريو", opening_balance=0)
        self.warehouse = Warehouse.objects.create(
            company=self.company, branch=self.branch, code="WH-S", name="مخزن السيناريو", is_default=True
        )
        # الحساب المخصص: هو محور السيناريو — الضريبة المرسملة لازم تتبعه
        # لا ١٢٠٠ المحفور.
        self.custom_inventory = ChartOfAccount.objects.create(
            company=self.company,
            code="1250",
            name_ar="مخزون مواد مخصص",
            kind=ChartOfAccount.Kind.ASSET,
            parent=get_account(self.company, "1200"),
        )
        self.codes = {code.code: code for code in seed_tax_codes(self.company)}

    # ————— قياسات —————
    def gl(self, code, as_of=None):
        lines = effective_journal_lines(self.company).filter(account__code=code)
        if as_of is not None:
            lines = lines.filter(entry__entry_date__lte=as_of)
        total = sum((line.debit - line.credit for line in lines), Decimal("0"))
        return money(total)

    def stock_qty(self, product):
        rows = Stock.objects.filter(company=self.company, branch=self.branch, product=product)
        return sum((row.quantity for row in rows), Decimal("0"))

    def book_value(self, product):
        return money(stock_value(self.company, self.branch, product, warehouse=self.warehouse))

    def assert_trial_balance(self, as_of=TODAY):
        tb = trial_balance(self.company, date_to=as_of)
        self.assertEqual(money(tb["totals"]["debit"]), money(tb["totals"]["credit"]), "ميزان المراجعة غير متوازن")
        return {row["code"]: row for row in tb["rows"]}

    def assert_inventory_matches_book(self, product, *, stage):
        """حساب المخزون المخصص = قيمة المخزون المتبقية فعلًا (بالقرش)."""
        self.assertEqual(self.gl("1250"), self.book_value(product), f"{stage}: ١٢٥٠ لا يساوي قيمة المخزون")

    def assert_balanced_ledger(self, *, stage):
        entries = effective_journal_lines(self.company)
        debit = sum((line.debit for line in entries), Decimal("0"))
        credit = sum((line.credit for line in entries), Decimal("0"))
        self.assertEqual(money(debit), money(credit), f"{stage}: مدين ≠ دائن في الأستاذ")


class PurchaseWithCustomAccountScenario(InventoryCycleBase):
    """السيناريو ١: شراء ٢٠×١٠٠ بضريبة ٥٪ غير قابلة + بيع ٨ + مرتجع ٢."""

    def _run_cycle(self, *, via_grn):
        """الدورة كاملة، وترجع (المنتج، الفاتورة، البيع، المرتجع).

        via_grn=True: شراء عبر أمر شراء وإذن استلام ثم فاتورة مربوطة بالإذن
        (المسار الحقيقي للشركات: البضاعة تصل قبل الفاتورة).
        via_grn=False: فاتورة شراء مباشرة تستلم المخزون بنفسها.
        """
        product = Product.objects.create(
            company=self.company,
            name="صنف بحساب مخزون مخصص",
            sku="CYC-1",
            purchase_price=Decimal("100"),
            sale_price=Decimal("250"),
            cost_method="FIFO",
            inventory_account=self.custom_inventory,
        )
        grn = None
        grl = None
        order = None
        if via_grn:
            # أمر شراء ٢٠ × ١٠٠ = ٢٠٠٠، وإذن استلام في المخزن المخصص.
            order = PurchaseOrder.objects.create(
                company=self.company,
                branch=self.branch,
                supplier=self.supplier,
                number="PO-CYC-1",
                order_date=TODAY,
                status=PurchaseOrder.Status.APPROVED,
            )
            pol = PurchaseOrderLine.objects.create(
                order=order, product=product, quantity=Decimal("20"), unit_cost=Decimal("100"), tax_rate=Decimal("0")
            )
            grn = GoodsReceiptNote.objects.create(
                company=self.company,
                branch=self.branch,
                supplier=self.supplier,
                purchase_order=order,
                warehouse=self.warehouse,
                number="GRN-CYC-1",
                receipt_date=TODAY,
            )
            grl = GoodsReceiptLine.objects.create(
                goods_receipt=grn,
                purchase_order_line=pol,
                product=product,
                received_quantity=Decimal("20"),
                unit_cost=Decimal("100"),
            )
            post_goods_receipt(grn, user=self.user)
            # إذن الاستلام: مدين ١٢٥٠ ٢٠٠٠ / دائن ٢٠٢٠ ٢٠٠٠.
            self.assertEqual(self.gl("1250"), Decimal("2000.00"), "قيمة إذن الاستلام على الحساب المخصص")
            self.assertEqual(self.gl("2020"), Decimal("-2000.00"), "ذمة الاستلام")

        # فاتورة الشراء: ٢٠ × ١٠٠ + ٥٪ غير قابلة للاسترداد = ١٠٠.
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number="PI-CYC-1",
            invoice_date=TODAY,
            goods_receipt=grn,
            purchase_order=order,
            warehouse=None if via_grn else self.warehouse,
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=product,
            quantity=Decimal("20"),
            unit_cost=Decimal("100"),
            tax_rate=Decimal("5"),
            tax_code=self.codes["VAT-5-SCHEDULE"],
            goods_receipt_line=grl,
        )
        post_purchase_invoice(invoice, user=self.user)

        # بعد الفاتورة: المخزون ٢١٠٠ (٢٠٠٠ + ١٠٠ ضريبة مرسملة)، والذمة ٢١٠٠.
        self.assertEqual(self.book_value(product), Decimal("2100.00"), "قيمة المخزون بعد رسملة الضريبة")
        if via_grn:
            self.assertEqual(self.gl("2020"), Decimal("0.00"), "٢٠٢٠ يُقفل بالفاتورة")

        # بيع ٨ × ٢٥٠ = ٢٠٠٠، والتكلفة ٨ × ١٠٥ = ٨٤٠.
        sale = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            invoice_date=TODAY,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            warehouse=self.warehouse,
            created_by=self.user,
        )
        sale_line = SalesInvoiceLine.objects.create(
            invoice=sale, product=product, quantity=Decimal("8"), unit_price=Decimal("250")
        )
        post_sales_invoice(sale, created_by=self.user)
        self.assertEqual(self.book_value(product), Decimal("1260.00"), "قيمة المخزون بعد البيع (١٢×١٠٥)")

        # مرتجع بيع ٢ × ٢٥٠ = ٥٠٠، والمخزون يرجع بتكلفته ٢١٠.
        sales_return = SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            sales_invoice=sale,
            return_date=TODAY,
            created_by=self.user,
        )
        SalesReturnLine.objects.create(
            sales_return=sales_return,
            invoice_line=sale_line,
            product=product,
            quantity=Decimal("2"),
            unit_price=Decimal("250"),
            tax_rate=Decimal("0"),
        )
        post_sales_return(sales_return, created_by=self.user)
        return product, invoice, sale, sales_return

    def test_01_full_cycle_ledger_matches_inventory_book(self):
        """الأستاذ = دفتر المخزون في الآخر: ١٤ وحدة بقيمة ١٤٧٠، وأستاذ متوازن.

        المسار هنا فاتورة شراء مباشرة (تستلم المخزون بنفسها)، لأن مسار
        إذن الاستلام لا يُرحَّل أصلًا مع حساب مخزون مخصص — انظر 01b.
        """
        product, _invoice, _sale, _sales_return = self._run_cycle(via_grn=False)

        # ٢٠ − ٨ + ٢ = ١٤ وحدة، والتكلفة ١٠٥ للوحدة (٢١٠٠ ÷ ٢٠).
        self.assertEqual(self.stock_qty(product), Decimal("14"))
        self.assertEqual(self.book_value(product), Decimal("1470.00"), "قيمة المخزون المتبقية")

        # مجموع حسابي المخزون (المخصص + ١٢٠٠) = قيمة المخزون المتبقية.
        inventory_accounts_total = self.gl("1250") + self.gl("1200")
        self.assertEqual(inventory_accounts_total, self.book_value(product), "الأستاذ ≠ دفتر المخزون")

        self.assert_balanced_ledger(stage="بعد المرتجع")
        self.assert_trial_balance()

        # قائمة الدخل: إيراد ٢٠٠٠ − ٥٠٠ = ١٥٠٠، وتكلفة ٨٤٠ − ٢١٠ = ٦٣٠.
        statement = income_statement(self.company, TODAY, TODAY)
        self.assertEqual(money(statement["revenue"]), Decimal("1500.00"), "الإيراد الصافي")
        self.assertEqual(money(statement["cogs"]), Decimal("630.00"), "تكلفة المبيعات الصافية")
        self.assertEqual(money(statement["net_income"]), Decimal("870.00"), "صافي الربح")

    def test_01b_nonrec_tax_follows_the_product_inventory_account(self):
        """#1034: الضريبة غير القابلة للاسترداد لازم تقع على ١٢٥٠ لا على ١٢٠٠.

        المتوقع الصحيح بعد الدورة: ١٢٥٠ = ١٤٧٠ (قيمة المخزون كاملة)،
        و١٢٠٠ = صفر. السلوك الحالي: ١٢٥٠ = ١٣٧٠ و١٢٠٠ = ١٠٠، لأن
        `_inventory_entries_lines` في مسار الفاتورة المرتبطة بإذن استلام
        تجد `inventory_entries` فارغة فتسقط على ١٢٠٠ المحفور.
        """
        product, _invoice, _sale, _sales_return = self._run_cycle(via_grn=True)
        self.assertEqual(
            self.gl("1250"),
            self.book_value(product),
            "الضريبة المرسملة لم تتبع حساب مخزون الصنف (١٢٥٠)",
        )
        self.assertEqual(self.gl("1200"), Decimal("0.00"), "١٢٠٠ استقبل ضريبة صنف له حساب مخزون مخصص")


class ShortageNrvCycleScenario(InventoryCycleBase):
    """السيناريو ٢: عجز جرد ← NRV ← بيع ← مرتجع، ومطابقة بعد كل مرحلة."""

    def setUp(self):
        super().setUp()
        # ١٠٠ وحدة × ١٠٠ = ١٠٠٠٠ — شراء مباشر بلا إذن استلام (الدورة هنا
        # عن الجرد والتقييم، والرسملة مغطاة في السيناريو ١).
        self.product = Product.objects.create(
            company=self.company,
            name="صنف عجز وتقييم",
            sku="CYC-2",
            purchase_price=Decimal("100"),
            sale_price=Decimal("150"),
            cost_method="FIFO",
            inventory_account=self.custom_inventory,
        )
        self.warehouse = Warehouse.objects.get(company=self.company, code="WH-S")
        self._purchase()

    def _purchase(self):
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number="PI-CYC-2",
            invoice_date=TODAY,
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("100"),
            unit_cost=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        post_purchase_invoice(invoice, user=self.user)

    def _check_stage(self, *, stage, qty, value, revenue, cogs, stock_difference, net):
        """مطابقة كاملة بعد مرحلة: مخزون + حساب مخصص + أستاذ + قائمة دخل."""
        self.assertEqual(self.stock_qty(self.product), Decimal(str(qty)), f"{stage}: كمية المخزون")
        self.assertEqual(self.book_value(self.product), money(value), f"{stage}: قيمة المخزون")
        self.assert_inventory_matches_book(self.product, stage=stage)
        self.assert_balanced_ledger(stage=stage)
        self.assert_trial_balance()
        statement = income_statement(self.company, TODAY, TODAY)
        self.assertEqual(money(statement["revenue"]), money(revenue), f"{stage}: الإيراد")
        self.assertEqual(money(statement["cogs"]), money(cogs), f"{stage}: تكلفة المبيعات")
        self.assertEqual(money(statement["stock_difference"]), money(stock_difference), f"{stage}: فرق المخزون")
        self.assertEqual(money(statement["net_income"]), money(net), f"{stage}: صافي الربح")

    def test_02_shortage_nrv_sale_return_reconciles_after_each_stage(self):
        # ————— المرحلة ٠: بعد الشراء —————
        self._check_stage(
            stage="بعد الشراء", qty=100, value="10000", revenue="0", cogs="0", stock_difference="0", net="0"
        )

        # ————— المرحلة ١: عجز جرد ١٠ وحدات (١٠٠٠) —————
        session = StockCountSession.objects.create(
            company=self.company,
            branch=self.branch,
            warehouse=self.warehouse,
            number="CNT-CYC-2",
            count_date=TODAY,
        )
        line = StockCountLine.objects.create(session=session, product=self.product)
        start_count_session(session)
        save_counted_quantities(session, counts=[{"line_id": line.pk, "counted_quantity": "90"}])
        submit_count_session(session)
        approve_count_session(session, created_by=self.approver)
        session.refresh_from_db()
        self.assertEqual(session.status, StockCountSession.Status.APPROVED)
        self.assertEqual(self.gl("5200"), Decimal("1000.00"), "العجز لم يُقيَّد على ٥٢٠٠")
        self._check_stage(
            stage="بعد عجز الجرد",
            qty=90,
            value="9000",
            revenue="0",
            cogs="0",
            stock_difference="1000",
            net="-1000",
        )

        # ————— المرحلة ٢: تسوية NRV إلى ٨٠ للوحدة (تخفيض ١٨٠٠) —————
        assessment = InventoryValuationAssessment.objects.create(
            company=self.company,
            branch=self.branch,
            warehouse=self.warehouse,
            product=self.product,
            assessment_date=TODAY,
            nrv_per_unit=Decimal("80"),
        )
        post_nrv_assessment(assessment, created_by=self.user)
        assessment.refresh_from_db()
        self.assertEqual(money(assessment.adjustment_amount), Decimal("1800.00"), "مبلغ تخفيض NRV")
        self.assertEqual(self.gl("5200"), Decimal("2800.00"), "العجز + التخفيض على ٥٢٠٠")
        self._check_stage(
            stage="بعد تسوية NRV",
            qty=90,
            value="7200",
            revenue="0",
            cogs="0",
            stock_difference="2800",
            net="-2800",
        )

        # ————— المرحلة ٣: بيع ٤٠ × ١٥٠ = ٦٠٠٠ بتكلفة ٤٠ × ٨٠ = ٣٢٠٠ —————
        sale = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            invoice_date=TODAY,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            warehouse=self.warehouse,
            created_by=self.user,
        )
        sale_line = SalesInvoiceLine.objects.create(
            invoice=sale, product=self.product, quantity=Decimal("40"), unit_price=Decimal("150")
        )
        post_sales_invoice(sale, created_by=self.user)
        self._check_stage(
            stage="بعد البيع",
            qty=50,
            value="4000",
            revenue="6000",
            cogs="3200",
            stock_difference="2800",
            net="0",
        )

        # ————— المرحلة ٤: مرتجع بيع ١٠ × ١٥٠ = ١٥٠٠ بتكلفة ٨٠٠ —————
        sales_return = SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            sales_invoice=sale,
            return_date=TODAY,
            created_by=self.user,
        )
        SalesReturnLine.objects.create(
            sales_return=sales_return,
            invoice_line=sale_line,
            product=self.product,
            quantity=Decimal("10"),
            unit_price=Decimal("150"),
            tax_rate=Decimal("0"),
        )
        post_sales_return(sales_return, created_by=self.user)
        self._check_stage(
            stage="بعد المرتجع",
            qty=60,
            value="4800",
            revenue="4500",
            cogs="2400",
            stock_difference="2800",
            net="-700",
        )
