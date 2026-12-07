"""fixes13 part V — مطابقة الأصول الثابتة وضريبة القيمة المضافة.

سيناريو واحد متكامل في شهر يناير 2026:
1. شراء أصل 120,000 بفاتورة مورّد، إهلاك يناير-مارس (2,000/شهر)،
   مطابقة سجل الأصول مع دفتر 1400/1410 قبل الاستبعاد وبعده
   (استبعاد 31 مارس بمتحصلات 110,000 وخسارة 4,000).
2. ضريبة قيمة مضافة عن يناير: شراء بضاعة 10,000 + 14% مدخلات
   1,400، بيع 20,000 + 14% مخرجات 2,800، صافي مستحق 1,400 يطابق
   رصيد 2100 في الدفتر، وبعد تسوية الإقرار يصفّر 2100.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account
from assets.models import Asset, AssetCategory
from assets.services import (
    acquire_asset_via_invoice,
    dispose_asset,
    next_asset_code,
    register_report,
    resolve_asset_accounts,
    run_monthly_depreciation,
    seed_asset_categories,
)
from assets.tests_methods import gl_balance, make_company
from core.services import create_fiscal_year
from partners.models import Customer, Supplier
from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine
from purchasing.services import post_purchase_invoice
from retail.models import Product, SalesInvoice, SalesInvoiceLine
from retail.services import post_sales_invoice
from tax.services import create_vat_return, settle_vat_return, submit_vat_return, vat_preview
from treasury.models import TreasuryAccount
from treasury.services import post_treasury_transaction

JAN_1 = datetime.date(2026, 1, 1)
JAN_31 = datetime.date(2026, 1, 31)
MAR_31 = datetime.date(2026, 3, 31)


class AssetsVatReconciliationTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        create_fiscal_year(self.company, 2026)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
        )
        post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind="RECEIPT",
            amount=Decimal("500000"),
            transaction_date=JAN_1,
            description="تمويل",
        )
        seed_asset_categories(self.company)
        self.category = AssetCategory.objects.get(company=self.company, code="equipment")
        self.supplier = Supplier.objects.create(company=self.company, name="مورّد المعدات")
        self.customer = Customer.objects.create(company=self.company, name="عميل اختبار")

    def _register_totals(self):
        totals = register_report(self.company)["totals"]
        return {k: Decimal(v) for k, v in totals.items()}

    def test_asset_lifecycle_and_vat_month_reconcile(self):
        # ---- 1) شراء أصل بفاتورة مورّد 120,000 في 1 يناير
        accounts = resolve_asset_accounts(self.company, category=self.category)
        asset = Asset.objects.create(
            company=self.company,
            branch=self.branch,
            category=self.category,
            code=next_asset_code(self.company),
            name_ar="معدة مطابقة",
            acquisition_date=JAN_1,
            depreciation_start_date=JAN_1,
            original_cost=Decimal("120000"),
            base_cost=Decimal("120000"),
            salvage_value=Decimal("0"),
            useful_life_months=60,
            depreciation_method="STRAIGHT_LINE",
            asset_account=accounts["asset_account"],
            accumulated_depreciation_account=accounts["accumulated_depreciation_account"],
            depreciation_expense_account=accounts["depreciation_expense_account"],
            disposal_gain_account=accounts["disposal_gain_account"],
            disposal_loss_account=accounts["disposal_loss_account"],
        )
        acquire_asset_via_invoice(
            asset,
            supplier=self.supplier,
            amount=Decimal("120000"),
            invoice_date=JAN_1,
            user=self.user,
        )
        self.assertEqual(gl_balance(self.company, "1400"), Decimal("120000"))
        self.assertEqual(gl_balance(self.company, "2000"), Decimal("-120000"))
        totals = self._register_totals()
        self.assertEqual(totals["cost"], Decimal("120000"))
        self.assertEqual(totals["accumulated"], Decimal("0"))
        self.assertEqual(totals["net_book_value"], Decimal("120000"))

        # ---- 2) إهلاك يناير-مارس: 2,000 × 3 = 6,000
        for month in (1, 2, 3):
            run_monthly_depreciation(self.company, 2026, month, user=self.user)
        self.assertEqual(gl_balance(self.company, "1400"), Decimal("120000"))
        self.assertEqual(gl_balance(self.company, "1410"), Decimal("-6000"))
        totals = self._register_totals()
        self.assertEqual(totals["cost"], gl_balance(self.company, "1400"))
        self.assertEqual(totals["accumulated"], -gl_balance(self.company, "1410"))
        self.assertEqual(totals["net_book_value"], Decimal("114000"))

        # ---- 3) استبعاد 31 مارس بمتحصلات 110,000: خسارة 4,000
        disposal = dispose_asset(
            asset,
            disposal_date=MAR_31,
            proceeds=Decimal("110000"),
            treasury_account_id=self.cash.pk,
            user=self.user,
        )
        self.assertEqual(disposal.accumulated_depreciation, Decimal("6000"))
        self.assertEqual(disposal.net_book_value, Decimal("114000"))
        self.assertEqual(disposal.loss, Decimal("4000"))
        self.assertEqual(disposal.gain, Decimal("0"))
        # الدفتر أُقفل والسجل خارج الإجماليات — الاثنان صفر.
        self.assertEqual(gl_balance(self.company, "1400"), Decimal("0"))
        self.assertEqual(gl_balance(self.company, "1410"), Decimal("0"))
        totals = self._register_totals()
        self.assertEqual(totals["cost"], Decimal("0"))
        self.assertEqual(totals["accumulated"], Decimal("0"))
        self.assertEqual(totals["net_book_value"], Decimal("0"))

        # ---- 4) ضريبة يناير: شراء 10×1,000 + 14% وبيع 2×10,000 + 14%
        product = Product.objects.create(
            company=self.company,
            name="صنف مطابقة",
            sku="V1",
            purchase_price=Decimal("1000"),
            sale_price=Decimal("10000"),
            cost_method="FIFO",
        )
        purchase = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number="PI-VAT-1",
            invoice_date=datetime.date(2026, 1, 10),
        )
        PurchaseInvoiceLine.objects.create(
            invoice=purchase,
            product=product,
            quantity=Decimal("10"),
            unit_cost=Decimal("1000"),
            tax_rate=Decimal("14"),
        )
        post_purchase_invoice(purchase, user=self.user)

        sale = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number="INV-VAT-1",
            invoice_date=datetime.date(2026, 1, 20),
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
        )
        SalesInvoiceLine.objects.create(
            invoice=sale,
            product=product,
            quantity=Decimal("2"),
            unit_price=Decimal("10000"),
            tax_rate=Decimal("14"),
        )
        post_sales_invoice(sale, created_by=self.user)

        # مدخلات 1,400 مدينًا ومخرجات 2,800 دائنًا على 2100:
        # الرصيد الدفتري دائن 1,400 = صافي الإقرار المستحق.
        preview = vat_preview(self.company, JAN_1, JAN_31)
        self.assertEqual(Decimal(preview["input_tax"]), Decimal("1400"))
        self.assertEqual(Decimal(preview["output_tax"]), Decimal("2800"))
        self.assertEqual(Decimal(preview["net_payable"]), Decimal("1400"))
        self.assertEqual(gl_balance(self.company, "2100"), Decimal("-1400"))
        self.assertEqual(-gl_balance(self.company, "2100"), Decimal(preview["net_payable"]))

        # ---- 5) إنشاء الإقرار وتقديمه وتسويته يصفّر 2100
        vat_return = create_vat_return(self.company, JAN_1, JAN_31, user=self.user)
        self.assertEqual(vat_return.input_tax, Decimal("1400"))
        self.assertEqual(vat_return.output_tax, Decimal("2800"))
        self.assertEqual(vat_return.net_payable, Decimal("1400"))
        submit_vat_return(vat_return, user=self.user)
        settle_vat_return(vat_return, treasury_account=self.cash, settlement_date=JAN_31, user=self.user)
        self.assertEqual(gl_balance(self.company, "2100"), Decimal("0"))
