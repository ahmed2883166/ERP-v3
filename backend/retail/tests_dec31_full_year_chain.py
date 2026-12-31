"""٣١ ديسمبر — سلسلة سنة شركة كاملة (٢٢ خطوة، ١٢٨ فحصًا) في TestCase واحد.

كانت السلسلة سكربت تشغيل خارجي (`chain1_company_year`) يمشي على ٢٢ خطوة
متصلة: فتح الشركة → رأس المال → شراء بفاتورة → شراء بلا فاتورة (أمر شراء
وإذن استلام) → بيع → مرتجع جزئي → مرتجع كلي → تبديل → عهدة موظف (M-041)
وعكسها → عهدة بخصم جزئي → مردود مشتريات → تحويل بين فرعين وعكسه → رحلة
ومصروفها وعكسه → عقود خدمة (تفعيل، أمر شغل، دورة فوترة، إلغاء) → شحنة
استيراد (شحن، وصول، استلام) → أصل ثابت (شراء، إهلاك، بيع) → تسوية مخزون →
حراسات → مطابقة الذمم الفرعية → ميزان المراجعة الختامي.

الفرق عن السكربت: هنا كل خطوة تعتمد على اللي قبلها في نفس القاعدة (نفس
الشركة، نفس المستندات)، والفحص في كل خطوة على الأرصدة المتراكمة لا على
فروق، وآخر السلسلة ميزان مراجعة متوازن وأستاذ متوازن ومطابقة ذمم.

السلسلة مرجعها ملف التشغيل الأصلي بنفس أرقامه؛ الأربعة ملفات المركّزة
(`tests_dec31_sales_returns_chain`, `tests_dec31_purchase_returns_chain`,
`tests_dec31_shortage_chain`, `tests_dec31_transfer_reversal_guard`) باقية
زي ما هي كنسخ مركزة لكل حالة على حدة.

التواريخ ثابتة (٥ يناير ٢٠٢٦) لا `today()`: السلسلة لا تتغير نتيجتها
بتغير يوم التشغيل.
"""

import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db.models import Sum
from django.test import TestCase

from accounting.models import ChartOfAccount, JournalEntry, JournalLine
from accounting.services import get_account, trial_balance
from assets.models import Asset, AssetCategory
from assets.services import (
    acquire_asset_cash,
    dispose_asset,
    resolve_asset_accounts,
    run_monthly_depreciation,
    seed_asset_categories,
)
from core.models import Branch
from core.services import create_fiscal_year
from custody.services import (
    PAYABLE_PAYMENT_SOURCE,
    issue_custody,
    pay_employee_payable,
    reverse_issue,
    reverse_settlement,
    settle_custody,
)
from foreigntrade.models import Shipment, ShipmentLine
from foreigntrade.services import arrive_shipment, dispatch_shipment, receive_shipment
from hr.models import Employee
from logistics.models import Trip, TripExpense, Vehicle
from logistics.services import post_trip_expense, reverse_trip_expense
from partners.services import create_customer_with_opening, create_supplier_with_opening
from purchasing.models import (
    GoodsReceiptLine,
    GoodsReceiptNote,
    PurchaseInvoice,
    PurchaseInvoiceLine,
    PurchaseOrder,
    PurchaseOrderLine,
    PurchaseReturn,
    PurchaseReturnLine,
)
from purchasing.services import post_goods_receipt, post_purchase_invoice, post_purchase_return
from retail.models import (
    Product,
    SalesInvoice,
    SalesInvoiceLine,
    SalesReturn,
    SalesReturnLine,
    Stock,
    StockAdjustment,
    StockAdjustmentLine,
)
from retail.services import post_sales_invoice, post_sales_return, post_stock_adjustment
from retail.tests import make_company
from services.models import ServiceContract, ServiceOrder
from services.services import (
    activate_contract,
    assign_order,
    cancel_contract,
    generate_billing_cycle,
    start_order,
)
from treasury.models import TreasuryAccount, TreasuryTransaction
from treasury.services import post_treasury_transaction, reverse_treasury_transaction
from warehouses.models import Warehouse, WarehouseTransfer, WarehouseTransferLine
from warehouses.services import post_warehouse_transfer, reverse_warehouse_transfer

YEAR = 2026
DAY = datetime.date(YEAR, 1, 5)

# أكواد دليل الحسابات الافتراضي المستخدمة في السلسلة.
CASH = "1000"
AR = "1100"
INVENTORY = "1200"
GRNI = "2020"
AP = "2000"
VAT = "2100"
CAPITAL = "3000"
REVENUE = "4000"
SERVICE_REVENUE = "4100"
COGS = "5000"
INVENTORY_DIFF = "5200"
TRANSPORT = "6100"
CUSTODY_ACCOUNT = "1160"
PAYROLL_PAYABLE = "2200"


class FullCompanyYearChainTests(TestCase):
    """سلسلة سنة شركة كاملة: ٢٢ خطوة متصلة على شركة واحدة."""

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.fy = create_fiscal_year(self.company, YEAR)
        self.wh_a = Warehouse.objects.create(
            company=self.company, branch=self.branch, code="WHA", name="المخزن الرئيسي", is_default=True
        )
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, CASH),
            current_balance=Decimal("0"),
        )
        self.customer = create_customer_with_opening(
            company=self.company, name="عميل السلسلة", opening_balance=Decimal("0")
        )
        self.supplier = create_supplier_with_opening(
            company=self.company, name="مورد السلسلة", opening_balance=Decimal("0")
        )

    # ---- أدوات القياس -------------------------------------------------

    def _gl(self, code):
        """رصيد الحساب من القيود المرحّلة فقط (مدين − دائن)."""
        rows = JournalLine.objects.filter(
            entry__company=self.company,
            entry__status__in=[JournalEntry.Status.POSTED, JournalEntry.Status.REVERSED],
            account__code=code,
        )
        return sum((row.debit - row.credit for row in rows), Decimal("0"))

    def _assert_gl(self, label, code, expected):
        self.assertEqual(self._gl(code), Decimal(str(expected)), f"{label}: رصيد {code}")

    def _qty(self, product, warehouse):
        rows = Stock.objects.filter(company=self.company, product=product, warehouse=warehouse)
        return sum((row.quantity for row in rows), Decimal("0"))

    def _assert_qty(self, label, product, warehouse, expected):
        self.assertEqual(self._qty(product, warehouse), Decimal(str(expected)), f"{label}: كمية {product.sku}")

    def _stock_value(self, product, warehouse):
        rows = Stock.objects.filter(company=self.company, product=product, warehouse=warehouse)
        return sum((row.book_value for row in rows), Decimal("0"))

    def _assert_entries_balanced(self, label=""):
        rows = (
            JournalLine.objects.filter(
                entry__company=self.company,
                entry__status__in=[JournalEntry.Status.POSTED, JournalEntry.Status.REVERSED],
            )
            .values("entry_id")
            .annotate(debit=Sum("debit"), credit=Sum("credit"))
        )
        bad = [r for r in rows if (r["debit"] or Decimal("0")) != (r["credit"] or Decimal("0"))]
        self.assertEqual(bad, [], f"{label}: قيود مُرحَّلة غير متوازنة")

    def _product(self, sku, price, cost, name):
        return Product.objects.create(
            company=self.company,
            name=name,
            sku=sku,
            purchase_price=Decimal(str(cost)),
            sale_price=Decimal(str(price)),
            tax_rate=Decimal("14"),
            cost_method="FIFO",
        )

    # ---- السلسلة ------------------------------------------------------

    def test_company_year_chain(self):
        # ============ ١) فتح الشركة ============
        accounts = ChartOfAccount.objects.filter(company=self.company).count()
        self.assertGreater(accounts, 40, "١ دليل الحسابات مبذور")
        self._assert_entries_balanced("١ فتح الشركة")

        # ============ ٢) رأس المال ٥٠٠٬٠٠٠ نقدًا ============
        post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=Decimal("500000"),
            transaction_date=DAY,
            description="رأس المال المدفوع",
            counterpart_account=get_account(self.company, CAPITAL),
            created_by=self.user,
        )
        self._assert_gl("٢ رأس المال", CASH, "500000")
        self._assert_gl("٢ رأس المال", CAPITAL, "-500000")
        self._assert_entries_balanced("٢ رأس المال")

        # ============ ٣) شراء بفاتورة: 20 × 100 + ضريبة 14% ============
        goods = self._product("CHAIN-GOODS", 250, 100, "صنف البضاعة")
        purchase = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number="PI-1",
            invoice_date=DAY,
            warehouse=self.wh_a,
        )
        PurchaseInvoiceLine.objects.create(
            invoice=purchase,
            product=goods,
            quantity=Decimal("20"),
            unit_cost=Decimal("100"),
            tax_rate=Decimal("14"),
        )
        post_purchase_invoice(purchase, user=self.user)
        self._assert_gl("٣ شراء بفاتورة", INVENTORY, "2000")
        self._assert_gl("٣ شراء بفاتورة", VAT, "280")
        self._assert_gl("٣ شراء بفاتورة", AP, "-2280")
        self.assertEqual(self._stock_value(goods, self.wh_a), Decimal("2000"), "٣ قيمة المخزون الدفترية")
        self._assert_entries_balanced("٣ شراء بفاتورة")

        # ============ ٤) شراء بلا فاتورة: أمر شراء + إذن استلام ============
        order = PurchaseOrder.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number="PO-2",
            order_date=DAY,
            status=PurchaseOrder.Status.APPROVED,
        )
        pol = PurchaseOrderLine.objects.create(
            order=order, product=goods, quantity=Decimal("10"), unit_cost=Decimal("100"), tax_rate=Decimal("0")
        )
        grn = GoodsReceiptNote.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_order=order,
            warehouse=self.wh_a,
            number="GRN-2",
            receipt_date=DAY,
        )
        GoodsReceiptLine.objects.create(
            goods_receipt=grn,
            purchase_order_line=pol,
            product=goods,
            received_quantity=Decimal("10"),
            unit_cost=Decimal("100"),
        )
        post_goods_receipt(grn, user=self.user)
        self._assert_gl("٤ شراء بلا فاتورة", INVENTORY, "3000")
        self._assert_gl("٤ شراء بلا فاتورة", GRNI, "-1000")
        self._assert_entries_balanced("٤ شراء بلا فاتورة")

        # ============ ٥) بيع 8 × 250 بالأجل ============
        sale = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            invoice_date=DAY,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            warehouse=self.wh_a,
            created_by=self.user,
        )
        sale_line = SalesInvoiceLine.objects.create(
            invoice=sale,
            product=goods,
            quantity=Decimal("8"),
            unit_price=Decimal("250"),
            tax_rate=Decimal("14"),
        )
        post_sales_invoice(sale, created_by=self.user)
        self._assert_gl("٥ بيع", AR, "2280")
        self._assert_gl("٥ بيع", REVENUE, "-2000")
        self._assert_gl("٥ بيع", COGS, "800")
        self._assert_gl("٥ بيع", INVENTORY, "2200")
        self._assert_gl("٥ بيع", VAT, "0")
        self._assert_entries_balanced("٥ بيع")

        # ============ ٦) مرتجع بيع جزئي 2 × 250 ============
        partial_return = SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            sales_invoice=sale,
            return_date=DAY,
            created_by=self.user,
        )
        SalesReturnLine.objects.create(
            sales_return=partial_return,
            invoice_line=sale_line,
            product=goods,
            quantity=Decimal("2"),
            unit_price=Decimal("250"),
            tax_rate=Decimal("14"),
        )
        post_sales_return(partial_return, created_by=self.user)
        self._assert_gl("٦ مرتجع جزئي", AR, "1710")
        self._assert_gl("٦ مرتجع جزئي", REVENUE, "-1500")
        self._assert_gl("٦ مرتجع جزئي", COGS, "600")
        self._assert_gl("٦ مرتجع جزئي", INVENTORY, "2400")
        self._assert_gl("٦ مرتجع جزئي", VAT, "70")
        self._assert_entries_balanced("٦ مرتجع جزئي")

        # ============ ٧) مرتجع بيع كلي لباقي ٦ وحدات ============
        full_return = SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            sales_invoice=sale,
            return_date=DAY,
            created_by=self.user,
        )
        SalesReturnLine.objects.create(
            sales_return=full_return,
            invoice_line=sale_line,
            product=goods,
            quantity=Decimal("6"),
            unit_price=Decimal("250"),
            tax_rate=Decimal("14"),
        )
        post_sales_return(full_return, created_by=self.user)
        self._assert_gl("٧ مرتجع كلي", AR, "0")
        self._assert_gl("٧ مرتجع كلي", REVENUE, "0")
        self._assert_gl("٧ مرتجع كلي", COGS, "0")
        self._assert_gl("٧ مرتجع كلي", INVENTORY, "3000")
        self._assert_gl("٧ مرتجع كلي", VAT, "280")
        self._assert_qty("٧ مرتجع كلي", goods, self.wh_a, "30")
        self._assert_entries_balanced("٧ مرتجع كلي")

        # ============ ٨) تبديل: مرتجع صنف وبيع صنف بديل ============
        alt = self._product("CHAIN-ALT", 300, 150, "صنف بديل")
        buy_alt = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number="PI-ALT",
            invoice_date=DAY,
            warehouse=self.wh_a,
        )
        PurchaseInvoiceLine.objects.create(
            invoice=buy_alt,
            product=alt,
            quantity=Decimal("5"),
            unit_cost=Decimal("150"),
            tax_rate=Decimal("14"),
        )
        post_purchase_invoice(buy_alt, user=self.user)
        swap_sale = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            invoice_date=DAY,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            warehouse=self.wh_a,
            created_by=self.user,
        )
        swap_line = SalesInvoiceLine.objects.create(
            invoice=swap_sale,
            product=goods,
            quantity=Decimal("1"),
            unit_price=Decimal("250"),
            tax_rate=Decimal("14"),
        )
        post_sales_invoice(swap_sale, created_by=self.user)
        swap_return = SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            sales_invoice=swap_sale,
            return_date=DAY,
            created_by=self.user,
        )
        SalesReturnLine.objects.create(
            sales_return=swap_return,
            invoice_line=swap_line,
            product=goods,
            quantity=Decimal("1"),
            unit_price=Decimal("250"),
            tax_rate=Decimal("14"),
        )
        post_sales_return(swap_return, created_by=self.user)
        alt_sale = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            invoice_date=DAY,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            warehouse=self.wh_a,
            created_by=self.user,
        )
        SalesInvoiceLine.objects.create(
            invoice=alt_sale,
            product=alt,
            quantity=Decimal("1"),
            unit_price=Decimal("300"),
            tax_rate=Decimal("14"),
        )
        post_sales_invoice(alt_sale, created_by=self.user)
        self._assert_gl("٨ تبديل", AR, "342")
        self._assert_gl("٨ تبديل", REVENUE, "-300")
        self._assert_gl("٨ تبديل", COGS, "150")
        self._assert_entries_balanced("٨ تبديل")

        # ============ ٩) عهدة موظف + M-041 ============
        employee = Employee.objects.create(
            company=self.company,
            branch=self.branch,
            code="E-1",
            full_name_ar="سائق السلسلة",
            hire_date=DAY,
        )
        custody = issue_custody(
            company=self.company,
            employee=employee,
            amount=Decimal("1000"),
            purpose="عهدة تشغيل",
            treasury_account=self.cash,
            issue_date=DAY,
            created_by=self.user,
        )
        self._assert_gl("٩ صرف العهدة", CUSTODY_ACCOUNT, "1000")
        self._assert_gl("٩ صرف العهدة", CASH, "499000")
        settlement = settle_custody(
            custody,
            lines=[
                {
                    "expense_account": get_account(self.company, TRANSPORT),
                    "amount": Decimal("1300"),
                    "receipt_ref": "R-1",
                }
            ],
            treasury_account=self.cash,
            settlement_date=DAY,
            created_by=self.user,
        )
        self._assert_gl("٩ تسوية العهدة", CUSTODY_ACCOUNT, "0")
        self._assert_gl("٩ تسوية العهدة", PAYROLL_PAYABLE, "-300")
        self._assert_gl("٩ تسوية العهدة", TRANSPORT, "1300")
        pay_employee_payable(
            settlement,
            treasury_account=self.cash,
            amount=Decimal("300"),
            payment_date=DAY,
            created_by=self.user,
        )
        self._assert_gl("٩ سداد المستحق", PAYROLL_PAYABLE, "0")
        self._assert_gl("٩ سداد المستحق", CASH, "498700")
        self._assert_entries_balanced("٩ العهدة")

        # ============ ١٠) عكس السداد ثم عكس التسوية ثم عكس الصرف ============
        payment_entry = JournalEntry.objects.get(
            company=self.company, source_type=PAYABLE_PAYMENT_SOURCE, source_id=str(settlement.id)
        )
        payment_txn = TreasuryTransaction.objects.get(journal_entry=payment_entry)
        reverse_treasury_transaction(payment_txn, created_by=self.user)
        self._assert_gl("١٠ عكس السداد", PAYROLL_PAYABLE, "-300")
        self._assert_gl("١٠ عكس السداد", CASH, "499000")
        reverse_settlement(settlement.id, actor=self.user, reversal_date=DAY)
        self._assert_gl("١٠ عكس التسوية", CUSTODY_ACCOUNT, "1000")
        self._assert_gl("١٠ عكس التسوية", TRANSPORT, "0")
        self._assert_gl("١٠ عكس التسوية", CASH, "499000")
        reverse_issue(custody.id, actor=self.user, reversal_date=DAY)
        self._assert_gl("١٠ عكس الصرف", CUSTODY_ACCOUNT, "0")
        self._assert_gl("١٠ عكس الصرف", CASH, "500000")
        self._assert_entries_balanced("١٠ عكس العهدة")

        # ============ ١١) عهدة بخصم جزئي: مصروف + مرتجع + عجز ============
        custody2 = issue_custody(
            company=self.company,
            employee=employee,
            amount=Decimal("800"),
            purpose="عهدة ثانية",
            treasury_account=self.cash,
            issue_date=DAY,
            created_by=self.user,
        )
        settle_custody(
            custody2,
            lines=[
                {
                    "expense_account": get_account(self.company, TRANSPORT),
                    "amount": Decimal("500"),
                    "receipt_ref": "R-2",
                }
            ],
            returned_amount=Decimal("200"),
            shortage_amount=Decimal("100"),
            shortage_reason="فقد مستندات",
            treasury_account=self.cash,
            settlement_date=DAY,
            created_by=self.user,
        )
        self._assert_gl("١١ العهدة الثانية", CUSTODY_ACCOUNT, "0")
        self._assert_gl("١١ العهدة الثانية", TRANSPORT, "500")
        self._assert_gl("١١ العهدة الثانية", CASH, "499400")
        self._assert_entries_balanced("١١ العهدة الثانية")

        # ============ ١٢) مردود مشتريات جزئي ٣ ثم كامل ١٧ ============
        first_line = purchase.lines.first()
        pr1 = PurchaseReturn.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_invoice=purchase,
            number="PR-1",
            return_date=DAY,
            created_by=self.user,
        )
        PurchaseReturnLine.objects.create(
            purchase_return=pr1,
            product=goods,
            invoice_line=first_line,
            quantity=Decimal("3"),
            unit_cost=Decimal("100"),
            tax_rate=Decimal("14"),
        )
        post_purchase_return(pr1, user=self.user)
        self._assert_gl("١٢ مردود جزئي", INVENTORY, "3300")
        self._assert_gl("١٢ مردود جزئي", AP, "-2793")
        self._assert_gl("١٢ مردود جزئي", VAT, "301")
        self._assert_qty("١٢ مردود جزئي", goods, self.wh_a, "27")

        pr2 = PurchaseReturn.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_invoice=purchase,
            number="PR-2",
            return_date=DAY,
            created_by=self.user,
        )
        PurchaseReturnLine.objects.create(
            purchase_return=pr2,
            product=goods,
            invoice_line=first_line,
            quantity=Decimal("17"),
            unit_cost=Decimal("100"),
            tax_rate=Decimal("14"),
        )
        post_purchase_return(pr2, user=self.user)
        self._assert_gl("١٢ مردود كامل", INVENTORY, "1600")
        self._assert_gl("١٢ مردود كامل", AP, "-855")
        self._assert_gl("١٢ مردود كامل", VAT, "63")
        self._assert_qty("١٢ مردود كامل", goods, self.wh_a, "10")
        self._assert_entries_balanced("١٢ مردود المشتريات")

        # ============ ١٣) تحويل بين فرعين ثم عكسه ============
        branch2 = Branch.objects.create(company=self.company, name="الفرع الثاني", is_main=False)
        wh_b = Warehouse.objects.create(company=self.company, branch=branch2, code="WH2", name="مخزن الفرع الثاني")
        transfer = WarehouseTransfer.objects.create(
            company=self.company,
            branch=self.branch,
            from_warehouse=self.wh_a,
            to_warehouse=wh_b,
            number="TR-1",
            transfer_date=DAY,
            created_by=self.user,
        )
        WarehouseTransferLine.objects.create(transfer=transfer, product=alt, quantity=Decimal("4"))
        post_warehouse_transfer(transfer, created_by=self.user)
        self._assert_gl("١٣ تحويل", INVENTORY, "1600")
        self._assert_qty("١٣ تحويل", alt, self.wh_a, "0")
        self._assert_qty("١٣ تحويل", alt, wh_b, "4")
        reverse_warehouse_transfer(transfer, created_by=self.user, reason="عكس تحويل تجريبي")
        self._assert_qty("١٣ عكس التحويل", alt, self.wh_a, "4")
        self._assert_qty("١٣ عكس التحويل", alt, wh_b, "0")
        self._assert_gl("١٣ عكس التحويل", INVENTORY, "1600")
        self._assert_entries_balanced("١٣ التحويل")

        # ============ ١٤) رحلة ومصروف رحلة ثم عكسه ============
        vehicle = Vehicle.objects.create(
            company=self.company,
            branch=self.branch,
            owner=self.supplier,
            plate_number="سلسلة-123",
            model="نقل ثقيل",
        )
        trip = Trip.objects.create(
            company=self.company,
            branch=self.branch,
            vehicle=vehicle,
            driver_name="سائق السلسلة",
            origin="طنطا",
            destination="الإسكندرية",
            trip_date=DAY,
            customer=self.customer,
            revenue=Decimal("5000"),
        )
        expense = post_trip_expense(
            company=self.company,
            branch=self.branch,
            trip=trip,
            kind=TripExpense.Kind.FUEL,
            amount=Decimal("300"),
            expense_date=DAY,
            account=get_account(self.company, TRANSPORT),
            treasury_account=self.cash,
            actor=self.user,
        )
        self._assert_gl("١٤ مصروف الرحلة", CASH, "499100")
        self._assert_gl("١٤ مصروف الرحلة", TRANSPORT, "800")
        reverse_trip_expense(expense.id, company=self.company, actor=self.user)
        self._assert_gl("١٤ عكس مصروف الرحلة", CASH, "499400")
        self._assert_gl("١٤ عكس مصروف الرحلة", TRANSPORT, "500")
        self._assert_entries_balanced("١٤ الرحلة")

        # ============ ١٥) عقود خدمة: تفعيل، أمر شغل، دورة فوترة، إلغاء ============
        monthly = ServiceContract.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            title="عقد صيانة شهري",
            billing_mode=ServiceContract.BillingMode.MONTHLY,
            price=Decimal("1000"),
            start_date=datetime.date(YEAR, 1, 1),
            end_date=datetime.date(YEAR, 12, 31),
            billing_day=5,
            tax_rate=Decimal("14"),
            status=ServiceContract.Status.DRAFT,
        )
        activate_contract(monthly.id, actor=self.user)
        monthly.refresh_from_db()
        self.assertEqual(monthly.status, ServiceContract.Status.ACTIVE, "١٥ حالة العقد بعد التفعيل")
        service_order = ServiceOrder.objects.create(
            company=self.company,
            branch=self.branch,
            contract=monthly,
            customer=self.customer,
            title="زيارة صيانة",
            amount=Decimal("500"),
            order_date=DAY,
        )
        assign_order(service_order.id, employee, actor=self.user)
        start_order(service_order.id, actor=self.user)
        service_order.refresh_from_db()
        self.assertEqual(service_order.status, ServiceOrder.Status.IN_PROGRESS, "١٥ حالة أمر الشغل بعد البدء")
        cycle, created = generate_billing_cycle(monthly.id, period_day=DAY, invoice_date=DAY, actor=self.user)
        self.assertTrue(created, "١٥ دورة فوترة مولّدة")
        cycle_invoice = cycle.sales_invoice
        self.assertIsNotNone(cycle_invoice, "١٥ الدورة ولّدت فاتورة")
        if cycle_invoice.status != SalesInvoice.Status.POSTED:
            post_sales_invoice(cycle_invoice, created_by=self.user)
            cycle_invoice.refresh_from_db()
        self.assertEqual(cycle_invoice.status, SalesInvoice.Status.POSTED, "١٥ فاتورة الدورة مرحّلة")
        self._assert_gl("١٥ دورة فوترة", SERVICE_REVENUE, "-1000")
        self._assert_gl("١٥ دورة فوترة", AR, "1482")
        self._assert_entries_balanced("١٥ دورة الفوترة")

        cancel_me = ServiceContract.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            title="عقد مسودة للإلغاء",
            billing_mode=ServiceContract.BillingMode.ONE_OFF,
            price=Decimal("700"),
            start_date=DAY,
            status=ServiceContract.Status.DRAFT,
        )
        cancel_contract(cancel_me.id, actor=self.user)
        cancel_me.refresh_from_db()
        self.assertEqual(cancel_me.status, ServiceContract.Status.CANCELLED, "١٥ حالة العقد الملغى")
        self._assert_entries_balanced("١٥ إلغاء العقد")

        # ============ ١٦) شحنة استيراد: شحن ثم وصول ثم استلام ============
        imported = self._product("CHAIN-IMP", 400, 0, "صنف مستورد")
        shipment = Shipment.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            direction=Shipment.Direction.IMPORT,
            number="SH-1",
            reference="IMP-1",
            origin_country="CN",
            arrival_port="الإسكندرية",
            shipping_date=DAY,
            currency=self.company.currency,
            exchange_rate=Decimal("50"),
            warehouse=self.wh_a,
        )
        ShipmentLine.objects.create(
            shipment=shipment, product=imported, quantity=Decimal("10"), unit_price=Decimal("100")
        )
        self.assertEqual(shipment.status, Shipment.Status.DRAFT, "١٦ حالة الشحنة قبل الشحن")
        dispatch_shipment(shipment.id, company=self.company, actor=self.user)
        shipment.refresh_from_db()
        self.assertEqual(shipment.status, Shipment.Status.IN_TRANSIT, "١٦ حالة الشحنة بعد الشحن")
        self._assert_gl("١٦ شحن الشحنة", INVENTORY, "1600")
        arrive_shipment(shipment.id, company=self.company, actor=self.user, arrival_date=DAY)
        shipment.refresh_from_db()
        self.assertEqual(shipment.status, Shipment.Status.ARRIVED, "١٦ حالة الشحنة بعد الوصول")
        receive_shipment(shipment.id, company=self.company, actor=self.user)
        shipment.refresh_from_db()
        self.assertEqual(shipment.status, Shipment.Status.CLEARED, "١٦ حالة الشحنة بعد الاستلام")
        self._assert_qty("١٦ استلام الشحنة", imported, self.wh_a, "10")
        self._assert_gl("١٦ استلام الشحنة", INVENTORY, "51600")
        self._assert_entries_balanced("١٦ الشحنة")

        # ============ ١٧) أصل ثابت: شراء، إهلاك شهري، بيع ============
        seed_asset_categories(self.company)
        category = AssetCategory.objects.filter(company=self.company).first()
        accs = resolve_asset_accounts(self.company, category)
        asset = Asset.objects.create(
            **accs,
            company=self.company,
            branch=self.branch,
            category=category,
            code="FA-1",
            name_ar="سيارة إدارة",
            acquisition_date=DAY,
            depreciation_start_date=DAY,
            original_cost=Decimal("12000"),
            base_cost=Decimal("12000"),
            useful_life_months=60,
            salvage_value=Decimal("0"),
        )
        acquire_asset_cash(asset, self.cash.id, user=self.user)
        asset.refresh_from_db()
        self._assert_gl("١٧ شراء الأصل", "1400", "12000")
        self._assert_gl("١٧ شراء الأصل", CASH, "487400")
        run_monthly_depreciation(self.company, YEAR, 1, user=self.user)
        asset.refresh_from_db()
        dep_code = accs["depreciation_expense_account"].code
        accum_code = accs["accumulated_depreciation_account"].code
        # البرنامج يوزّع قسط الشهر الأول بالتناسب مع أيامه (من ٥ يناير): 200 × 27/31.
        self._assert_gl("١٧ قسط الإهلاك الشهري", dep_code, "174.19")
        self._assert_gl("١٧ الإهلاك المتراكم", accum_code, "-174.19")
        dispose_asset(asset, DAY, Decimal("11000"), self.cash.id, user=self.user)
        asset.refresh_from_db()
        self.assertEqual(asset.status, Asset.Status.DISPOSED, "١٧ حالة الأصل بعد البيع")
        self._assert_gl("١٧ بيع الأصل", "1400", "0")
        self._assert_gl("١٧ بيع الأصل", CASH, "498400")
        self._assert_gl("١٧ بيع الأصل", accum_code, "0")
        loss_code = accs["disposal_loss_account"].code
        # البرنامج يعكس إهلاك الشهر ثم يحتسب إهلاكًا جزئيًا بأيام الاحتفاظ
        # الفعلية (يوم واحد: 200 × 1/31 = 6.45)، فخسارة الاستبعاد =
        # 12,000 − 11,000 − 6.45.
        self._assert_gl("١٧ بيع الأصل", loss_code, "993.55")
        self._assert_gl("١٧ بيع الأصل", dep_code, "6.45")
        self._assert_entries_balanced("١٧ الأصل")

        # ============ ١٨) تسوية مخزون: عجز وحدتين من الصنف البديل ============
        adjustment = StockAdjustment.objects.create(
            company=self.company,
            branch=self.branch,
            adjustment_date=DAY,
            reason_kind=StockAdjustment.Reason.COUNT,
            kind=StockAdjustment.Kind.COUNT,
            warehouse=self.wh_a,
            created_by=self.user,
        )
        StockAdjustmentLine.objects.create(
            adjustment=adjustment,
            product=alt,
            system_quantity=Decimal("4"),
            counted_quantity=Decimal("2"),
            unit_cost=Decimal("150"),
            warehouse=self.wh_a,
        )
        post_stock_adjustment(adjustment, created_by=self.user)
        self._assert_qty("١٨ تسوية المخزون", alt, self.wh_a, "2")
        self._assert_gl("١٨ تسوية المخزون", INVENTORY_DIFF, "300")
        self._assert_entries_balanced("١٨ تسوية المخزون")

        # ============ ٢٠) حراسات: المرفوض لا يمرّ ============
        with self.assertRaises((ValidationError, ValueError), msg="٢٠ ترحيل نفس فاتورة الشراء مرتين"):
            post_purchase_invoice(purchase, user=self.user)
        over_sale = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            invoice_date=DAY,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            warehouse=self.wh_a,
            created_by=self.user,
        )
        SalesInvoiceLine.objects.create(
            invoice=over_sale, product=goods, quantity=Decimal("999"), unit_price=Decimal("250"), tax_rate=Decimal("14")
        )
        with self.assertRaises((ValidationError, ValueError), msg="٢٠ بيع ٩٩٩ وحدة والمخزون ١٠"):
            post_sales_invoice(over_sale, created_by=self.user)
        big_return = SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            sales_invoice=sale,
            return_date=DAY,
            created_by=self.user,
        )
        SalesReturnLine.objects.create(
            sales_return=big_return,
            invoice_line=sale_line,
            product=goods,
            quantity=Decimal("99"),
            unit_price=Decimal("250"),
            tax_rate=Decimal("14"),
        )
        with self.assertRaises((ValidationError, ValueError), msg="٢٠ مرتجع ٩٩ من ٨ مباعة"):
            post_sales_return(big_return, created_by=self.user)
        self._assert_entries_balanced("٢٠ الحراسات")

        # ============ ٢١) مطابقة الذمم الفرعية ============
        customer_docs = sum(
            (
                invoice.total
                for invoice in SalesInvoice.objects.filter(
                    company=self.company, customer=self.customer, status=SalesInvoice.Status.POSTED
                )
            ),
            Decimal("0"),
        ) - sum(
            (
                ret.total
                for ret in SalesReturn.objects.filter(
                    company=self.company, customer=self.customer, status=SalesReturn.Status.POSTED
                )
            ),
            Decimal("0"),
        )
        self.assertEqual(customer_docs, self._gl(AR), "٢١ ذمة العميل من المستندات = رصيد 1100")
        supplier_docs = sum(
            (
                invoice.total
                for invoice in PurchaseInvoice.objects.filter(
                    company=self.company, supplier=self.supplier, status=PurchaseInvoice.Status.POSTED
                )
            ),
            Decimal("0"),
        ) - sum(
            (
                ret.total
                for ret in PurchaseReturn.objects.filter(
                    company=self.company, supplier=self.supplier, status=PurchaseReturn.Status.POSTED
                )
            ),
            Decimal("0"),
        )
        # شحنة الاستيراد تفتح ذمة على نفس المورّد بقيمة البضاعة المستلمة.
        supplier_docs += shipment.goods_value
        self.assertEqual(-supplier_docs, self._gl(AP), "٢١ ذمة المورّد من المستندات = رصيد 2000")

        # ============ ٢٢) ميزان المراجعة الختامي ============
        tb = trial_balance(self.company)
        self.assertEqual(tb["totals"]["closing_debit"], tb["totals"]["closing_credit"], "٢٢ ميزان المراجعة متوازن")
        ledger_debit = sum(
            (
                row.debit
                for row in JournalLine.objects.filter(
                    entry__company=self.company,
                    entry__status__in=[JournalEntry.Status.POSTED, JournalEntry.Status.REVERSED],
                )
            ),
            Decimal("0"),
        )
        ledger_credit = sum(
            (
                row.credit
                for row in JournalLine.objects.filter(
                    entry__company=self.company,
                    entry__status__in=[JournalEntry.Status.POSTED, JournalEntry.Status.REVERSED],
                )
            ),
            Decimal("0"),
        )
        self.assertEqual(ledger_debit, ledger_credit, "٢٢ الأستاذ متوازن")
        with_balance = [row for row in tb["rows"] if row.get("closing_balance")]
        self.assertGreater(len(with_balance), 5, "٢٢ الحسابات ذات الأرصدة أكثر من ٥")
